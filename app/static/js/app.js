// Small vanilla JS glue for the portal.
// No framework; keeps the single static asset under 2 kB.

(function () {
  "use strict";

  // -------- htmx CSRF header --------
  // HTMX fires ``htmx:configRequest`` on every request just before it goes
  // out; we attach the double-submit token as ``X-CSRF-Token`` so the
  // backend's ``verify_csrf`` dependency accepts it on non-GET requests.
  // The token travels via the ``csrftoken`` cookie (stamped by
  // ``CsrfCookieMiddleware``) — we read it here instead of relying on a
  // template-rendered global, which avoids stale tokens on long-lived pages
  // and keeps base.html free of inline handlers (CSP-safe).
  function readCsrfCookie() {
    var name = "csrftoken=";
    var parts = (document.cookie || "").split(";");
    for (var i = 0; i < parts.length; i += 1) {
      var part = parts[i].trim();
      if (part.indexOf(name) === 0) return part.substring(name.length);
    }
    return "";
  }

  document.addEventListener("htmx:configRequest", function (evt) {
    // Item autosave: send the value this field had when the page last
    // heard from the server (a colleague's newer value is then refused,
    // not overwritten) and the total the page shows, so the total card is
    // refreshed only when nobody else changed the order (LOGIC-2).
    var src = evt.detail && evt.detail.elt;
    if (isItemField(src) && evt.detail.parameters) {
      // An unreadable number ("12-3") reports an empty value, which the
      // server would take for "remove the price".
      if (src.validity && src.validity.badInput) {
        evt.preventDefault();
        src.setAttribute("data-unsaved", saveFailedText(src));
        refreshRow(src.closest(".item-row"));
        saveSettled(src);
        return;
      }
      evt.detail.parameters["base_" + src.name] = src.getAttribute("data-base") || "";
      src.setAttribute("data-sent", src.value);
      var card = document.getElementById("order-total-card");
      if (card && card.hasAttribute("data-expected-total")) {
        evt.detail.parameters["page_expected_total"] = card.getAttribute("data-expected-total");
      }
    }
    // Safe methods don't need a token; skip to avoid leaking it needlessly.
    var method = (evt.detail && evt.detail.verb ? String(evt.detail.verb) : "").toUpperCase();
    if (method === "GET" || method === "HEAD" || method === "OPTIONS") return;
    var token = readCsrfCookie();
    if (token && evt.detail && evt.detail.headers) {
      evt.detail.headers["X-CSRF-Token"] = token;
    }
  });

  // -------- item autosave (order detail) --------
  // Each input saves itself and is never replaced, so focus and a value
  // being typed survive the response. Failures must never look saved.
  function isItemField(el) {
    return !!(el && el.hasAttribute && el.hasAttribute("data-item-field"));
  }

  function saveFailedText(field) {
    var body = field.closest("[data-save-failed]");
    return body ? body.getAttribute("data-save-failed") : "Not saved.";
  }

  function isHtmlAnswer(xhr) {
    return (xhr.getResponseHeader("Content-Type") || "").indexOf("text/html") === 0;
  }

  function showRowError(field, text) {
    var row = field.closest(".item-row");
    var status = row && row.querySelector("[data-row-status]");
    if (!status) return;
    var box = document.createElement("div");
    box.className = "mt-1 text-xs font-medium text-red-600 dark:text-red-400";
    box.setAttribute("role", "alert");
    box.setAttribute("data-row-error", "1");
    box.textContent = text;
    status.replaceChildren(box);
    var tick = row.querySelector("[data-row-saved]");
    if (tick) tick.remove();
  }

  // htmx 2 does not swap 4xx/5xx answers by default. The server words
  // its own refusals (409 / 422) as the same fragments, so take them in;
  // a JSON error from request validation is not one of those.
  document.addEventListener("htmx:beforeSwap", function (evt) {
    var d = evt.detail || {};
    if (!isItemField(d.elt) || !d.xhr) return;
    if ((d.xhr.status === 409 || d.xhr.status === 422) && isHtmlAnswer(d.xhr)) {
      d.shouldSwap = true;
      d.isError = false;
    }
  });

  // ``data-unsaved`` on an input: what it shows is not what the server
  // has. It stays until that same input saves; a later save of another
  // input in the row must not make it look stored.
  function refreshRow(row) {
    if (!row) return;
    var unsaved = row.querySelectorAll("[data-item-field][data-unsaved]");
    row.classList.toggle("bg-red-50", unsaved.length > 0);
    row.classList.toggle("dark:bg-red-950/30", unsaved.length > 0);
    if (!unsaved.length) return;
    var texts = [];
    unsaved.forEach(function (el) {
      var text = el.getAttribute("data-unsaved");
      if (texts.indexOf(text) < 0) texts.push(text);
    });
    showRowError(unsaved[0], texts.join(" "));
  }

  // Runs before htmx sends the next queued save, which therefore already
  // compares against the value just stored.
  document.addEventListener("htmx:afterRequest", function (evt) {
    var field = evt.detail && evt.detail.elt;
    if (!isItemField(field)) return;
    saveSettled(field);
    var xhr = evt.detail.xhr;
    var row = field.closest(".item-row");
    if (!row) return;
    var answered = xhr && [200, 409, 422].indexOf(xhr.status) >= 0 && isHtmlAnswer(xhr);
    if (!answered) {
      field.setAttribute("data-unsaved", saveFailedText(field));
      refreshRow(row);
      return;
    }
    var status = row.querySelector("[data-row-status]");
    var values = {};
    try {
      values = JSON.parse((status && status.getAttribute("data-field-values")) || "{}");
    } catch (e) { /* keep the page's values */ }
    if (field.name in values) {
      var stored = String(values[field.name]);
      field.setAttribute("data-base", stored);
      // Show the stored form ("5.50" for "5.5"), unless the user has
      // already started on another value.
      if (field.value === field.getAttribute("data-sent")) field.value = stored;
    }
    var refusal = status && status.querySelector("[data-row-error]");
    if (!refusal) {
      field.removeAttribute("data-unsaved");
    } else if (field.value === field.getAttribute("data-base")) {
      // A colleague's value won and is on screen: nothing is unsaved, but
      // the next status button stops once so that it gets noticed.
      field.removeAttribute("data-unsaved");
      row.setAttribute("data-attention", "1");
    } else {
      field.setAttribute("data-unsaved", refusal.textContent.trim());
    }
    refreshRow(row);
  });

  // Saves on their way or queued. Forms wait for them (the quote must not
  // go out with the old price); leaving the page asks.
  var pendingSaves = [];
  document.addEventListener("change", function (event) {
    if (isItemField(event.target)) pendingSaves.push(event.target);
  }, true);
  function saveSettled(field) {
    var at = pendingSaves.indexOf(field);
    if (at >= 0) pendingSaves.splice(at, 1);
  }

  // A status button acts on what the page shows, so every item must be
  // stored first. True = stop, and the reason is scrolled into view.
  function itemsBlock() {
    var field = document.querySelector("[data-item-field][data-unsaved]");
    var row = field ? field.closest(".item-row") : document.querySelector(".item-row[data-attention]");
    if (!row) return false;
    document.querySelectorAll(".item-row[data-attention]").forEach(function (el) {
      el.removeAttribute("data-attention");
    });
    if (!row.querySelector("[data-row-error]")) return false; // replaced by a later save
    row.scrollIntoView({ block: "center" });
    return true;
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.requestSubmit) return;
    if ((form.getAttribute("method") || "").toLowerCase() !== "post") return;
    var isTransition = (form.getAttribute("action") || "").indexOf("/transitions/") >= 0;
    if (!pendingSaves.length && isTransition) {
      // Try once more: after a dropped connection this is all it takes.
      document.querySelectorAll("[data-item-field][data-unsaved]").forEach(function (el) {
        el.dispatchEvent(new Event("change", { bubbles: true }));
      });
    }
    if (!pendingSaves.length) {
      if (isTransition && itemsBlock()) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
      return;
    }
    event.preventDefault();
    event.stopImmediatePropagation();
    // One held submit per form: a second click must not send it twice.
    if (form.hasAttribute("aria-busy")) return;
    form.setAttribute("aria-busy", "true");
    form.classList.add("opacity-60");
    var submitter = event.submitter;
    var waited = 0;
    var timer = setInterval(function () {
      waited += 100;
      if (pendingSaves.length && waited < 15000) return;
      clearInterval(timer);
      form.removeAttribute("aria-busy");
      form.classList.remove("opacity-60");
      if (pendingSaves.length) {
        showRowError(pendingSaves[0], saveFailedText(pendingSaves[0]));
        pendingSaves[0].closest(".item-row").scrollIntoView({ block: "center" });
        return;
      }
      if (isTransition && itemsBlock()) return;
      form.requestSubmit(submitter || undefined);
    }, 100);
  }, true);
  window.addEventListener("beforeunload", function (event) {
    if (pendingSaves.length) event.preventDefault();
  });

  // The autosave response carries the total card out-of-band; copy its
  // ``data-expected-total`` into every confirm form on the page.
  document.addEventListener("htmx:oobAfterSwap", function (evt) {
    var old = evt.detail && evt.detail.target;
    if (!old || old.id !== "order-total-card") return;
    // ``target`` is the element that was replaced — read the live one.
    var card = document.getElementById("order-total-card");
    if (!card) return;
    var value = card.getAttribute("data-expected-total");
    if (value === null) return;
    var inputs = document.querySelectorAll('input[name="expected_total"]');
    for (var i = 0; i < inputs.length; i += 1) inputs[i].value = value;
  });

  // -------- upload size check before sending (Fable A-5) --------
  // The server refuses oversized files, but only after the whole body
  // crossed the network — on mobile data that is minutes for nothing,
  // and far over the limit the proxy answers with bare JSON.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    var inputs = form.querySelectorAll("input[type=file][data-max-bytes]");
    for (var i = 0; i < inputs.length; i += 1) {
      var input = inputs[i];
      var max = parseInt(input.getAttribute("data-max-bytes"), 10);
      var files = input.files || [];
      for (var j = 0; j < files.length; j += 1) {
        if (max && files[j].size > max) {
          event.preventDefault();
          event.stopImmediatePropagation();
          var box = form.querySelector("[data-upload-error]");
          if (!box) {
            box = document.createElement("p");
            box.setAttribute("role", "alert");
            box.setAttribute("data-upload-error", "1");
            box.className = "text-sm font-medium text-red-600 dark:text-red-400";
            input.insertAdjacentElement("afterend", box);
          }
          box.textContent = input.getAttribute("data-too-large") || "";
          return;
        }
      }
    }
  }, true);

  // -------- mobile nav toggle --------
  // The drawer replaces the inline nav below lg for staff, below md for
  // other visitors, or whenever the available width runs out.
  document.addEventListener("click", function (event) {
    var target = event.target.closest("#nav-toggle");
    if (!target) return;
    var drawer = document.getElementById("mobile-nav");
    if (!drawer) return;
    var open = drawer.classList.toggle("hidden") === false;
    target.setAttribute("aria-expanded", open ? "true" : "false");
  });

  // -------- print button --------
  // ``data-print`` buttons (e.g. "Print or save as PDF" on /dpa) open the
  // browser's print dialog; CSP forbids an inline ``onclick``.
  document.addEventListener("click", function (event) {
    if (!event.target.closest("[data-print]")) return;
    event.preventDefault();
    window.print();
  });

  // -------- clickable table rows --------
  // Rows in list tables carry ``data-href`` instead of an inline onclick
  // (CSP ``script-src 'self'`` forbids inline handlers). A middle-click
  // or ctrl/cmd-click should open in a new tab, matching native <a>.
  //
  // NOTE: we intentionally do NOT skip when ``closest('form')`` matches.
  // Orders list wraps the whole table body in a bulk-action form, so
  // "inside a form" would be true for every cell and the navigation
  // would never fire. We only skip on *interactive* elements (anchors,
  // buttons, inputs, labels, selects) — those are legit inline actions
  // we don't want to hijack.
  document.addEventListener("click", function (event) {
    var row = event.target.closest("[data-href]");
    if (!row) return;
    if (event.target.closest("a, button, input, select, textarea, label")) return;
    var href = row.getAttribute("data-href");
    if (!href) return;
    if (event.ctrlKey || event.metaKey || event.button === 1) {
      window.open(href, "_blank", "noopener");
    } else {
      window.location.href = href;
    }
  });

  // A middle-click fires ``auxclick``, never ``click`` — so the promise
  // above ("middle-click opens a new tab") only held on the real <a> in
  // the first cell (UX-05). Mirror it for the rest of the row.
  document.addEventListener("auxclick", function (event) {
    if (event.button !== 1) return;
    var row = event.target.closest("[data-href]");
    if (!row) return;
    if (event.target.closest("a, button, input, select, textarea, label")) return;
    var href = row.getAttribute("data-href");
    if (!href) return;
    event.preventDefault();
    window.open(href, "_blank", "noopener");
  });

  // -------- destructive-action confirmation --------
  // Forms that carry ``data-confirm="..."`` pop up the native confirm
  // dialog on submit; cancelling aborts the submission. Replaces the
  // inline ``onsubmit="return confirm(...)"`` that CSP blocked.
  document.addEventListener("submit", function (event) {
    var form = event.target.closest("form[data-confirm]");
    if (!form) return;
    var msg = form.getAttribute("data-confirm") || "";
    // Bulk forms carry a ``{count}`` placeholder filled with the number
    // of ticked rows, so "Change 7 orders?" names the real blast radius.
    if (msg.indexOf("{count}") !== -1) {
      var ticked = form.querySelectorAll("[data-bulk-row-checkbox]:checked").length;
      msg = msg.replace("{count}", String(ticked));
    }
    if (msg && !window.confirm(msg)) {
      event.preventDefault();
    }
  });

  // -------- submit-on-change selects --------
  // ``<select data-submit-on-change>`` submits its form as soon as the
  // value changes, so picking an order's owner is one interaction rather
  // than pick-then-click. Delegated because CSP forbids the inline
  // ``onchange`` this replaces. The paired ``[data-hide-when-js]``
  // fallback button is hidden here rather than in CSS, so it stays
  // visible — and the form stays usable — when scripts do not run.
  document.querySelectorAll("[data-hide-when-js]").forEach(function (el) {
    el.hidden = true;
  });

  document.addEventListener("change", function (event) {
    var select = event.target.closest("select[data-submit-on-change]");
    if (!select || !select.form) return;
    if (select.form.requestSubmit) {
      select.form.requestSubmit();
    } else {
      select.form.submit();
    }
  });

  // -------- submit button "busy" state --------
  // Prevents double-submit by disabling the form's submit button(s) after
  // the first submit. Swaps the label with a spinner + original text so
  // the click feels alive. A 5s fallback re-enables the button in case
  // nothing actually navigated (validation error, network hiccup) so the
  // user isn't stranded with a dead form.
  var SPINNER_SVG =
    '<svg xmlns="http://www.w3.org/2000/svg" class="inline-block h-4 w-4 animate-spin mr-2 -mt-0.5 align-middle" fill="none" viewBox="0 0 24 24">' +
    '<circle class="opacity-20" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>' +
    '<path class="opacity-80" fill="currentColor" d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z"></path>' +
    "</svg>";

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !(form instanceof HTMLFormElement)) return;
    // A cancelled ``data-confirm`` dialog prevents the submit; the buttons
    // must stay usable rather than spin for 5 s on a form that never left.
    if (event.defaultPrevented) return;
    // Skip forms that explicitly opt out — e.g. filters, search.
    if (form.hasAttribute("data-no-busy")) return;
    var buttons = form.querySelectorAll("button[type='submit'], input[type='submit']");
    // A file upload can take minutes on mobile data; re-enabling after 5 s
    // invited a second tap that restarted it. Uploads stay busy until the
    // page navigates (``pageshow`` below restores them after "Back").
    var longRunning = (form.getAttribute("enctype") || "").toLowerCase() === "multipart/form-data";
    buttons.forEach(function (btn) {
      if (btn.disabled) return;
      btn.disabled = true;
      btn.setAttribute("data-busy", "1");
      if (btn.tagName === "BUTTON") {
        btn.setAttribute("data-orig-text", btn.innerHTML);
        btn.innerHTML = SPINNER_SVG + btn.innerHTML;
      }
      if (longRunning) return;
      // Fallback re-enable: if nothing navigated after 5s (validation
      // failure from backend, network error), let the user try again.
      setTimeout(function () {
        if (!btn.isConnected) return;
        btn.disabled = false;
        btn.removeAttribute("data-busy");
        var orig = btn.getAttribute("data-orig-text");
        if (orig !== null) {
          btn.innerHTML = orig;
          btn.removeAttribute("data-orig-text");
        }
      }, 5000);
    });
  });

  // Back/forward cache: a page restored from bfcache keeps its busy
  // buttons disabled — un-busy them.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    document.querySelectorAll("[data-busy]").forEach(function (btn) {
      btn.disabled = false;
      btn.removeAttribute("data-busy");
      var orig = btn.getAttribute("data-orig-text");
      if (orig !== null) {
        btn.innerHTML = orig;
        btn.removeAttribute("data-orig-text");
      }
    });
  });

  // -------- flash message auto-dismiss --------
  // Success notices (``role="status"``, blue) fade out after 4s so the
  // user gets the confirmation but isn't left with a permanent banner.
  // Errors (``role="alert"``, red) stay — they usually need action.
  // Page banners that are also ``role="status"`` (public demo, trial /
  // early access) carry ``data-persistent``: they used to vanish after
  // 4 s along with the flashes, taking the demo's "fictional data" notice
  // and its blocked-action explanation with them.
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll('[role="status"]:not([data-persistent])').forEach(function (el) {
      setTimeout(function () {
        el.style.transition = "opacity 400ms ease";
        el.style.opacity = "0";
        setTimeout(function () {
          el.remove();
        }, 450);
      }, 4000);
    });
  });

  // -------- flash params out of the address bar (W2-5) --------
  // POST-redirect-GET flashes travel as ``?notice=`` / ``?error=``
  // (CLAUDE.md §9). Once rendered, drop them from the URL so a reload or
  // a copied link does not replay "Order submitted" — and a crafted link
  // cannot keep a fake message on screen after a refresh.
  (function () {
    if (!window.history || !window.history.replaceState || !window.URL) return;
    try {
      var url = new URL(window.location.href);
      if (!url.searchParams.has("notice") && !url.searchParams.has("error")) return;
      url.searchParams.delete("notice");
      url.searchParams.delete("error");
      window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
    } catch (e) {
      /* old browser — leave the URL alone */
    }
  })();

  // -------- theme toggle (system / light / dark) --------
  // The FOUC-prevention snippet in base.html <head> already applied the
  // correct `dark` class to <html>. Here we wire up the cycling button.
  // Cycle order: system → light → dark → system. Persists `theme` key in
  // localStorage; absence means "system" (follow prefers-color-scheme).
  function readTheme() {
    try {
      var v = localStorage.getItem("theme");
      return v === "light" || v === "dark" ? v : "system";
    } catch (e) {
      return "system";
    }
  }

  function writeTheme(mode) {
    try {
      if (mode === "system") localStorage.removeItem("theme");
      else localStorage.setItem("theme", mode);
    } catch (e) { /* ignore — storage might be blocked */ }
  }

  function applyTheme(mode) {
    var sysDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    var wantDark = mode === "dark" || (mode === "system" && sysDark);
    document.documentElement.classList.toggle("dark", wantDark);
  }

  function renderThemeButton(btn, mode) {
    // Toggle icon visibility — exactly one shows.
    var icons = btn.querySelectorAll("[data-theme-icon]");
    icons.forEach(function (el) {
      el.classList.toggle("hidden", el.getAttribute("data-theme-icon") !== mode);
    });
    // Update the theme label and the accessible name.
    var labelKey = "data-label-" + mode;
    var label = btn.getAttribute(labelKey) || btn.getAttribute("aria-label") || "";
    btn.setAttribute("aria-label", label);
    btn.setAttribute("title", label);
    var srLabel = btn.querySelector("[data-theme-label]");
    if (srLabel) srLabel.textContent = label;
  }

  // -------- orders list bulk selection --------
  // Toggles a sticky action bar (``[data-bulk-bar]``) once any row
  // checkbox in the orders list is ticked, and keeps the header
  // "select all" checkbox in sync with the row state (checked when all
  // rows are, indeterminate when some are). CSP-safe — no inline
  // handlers; we rely on data attributes only.
  function syncBulkBar() {
    var form = document.querySelector("[data-bulk-form]");
    if (!form) return;
    var rows = form.querySelectorAll("[data-bulk-row-checkbox]");
    var selected = 0;
    rows.forEach(function (cb) { if (cb.checked) selected += 1; });

    var bar = form.querySelector("[data-bulk-bar]");
    if (bar) {
      if (selected > 0) bar.classList.remove("hidden");
      else bar.classList.add("hidden");
    }
    var count = form.querySelector("[data-bulk-count]");
    if (count) count.textContent = String(selected);

    var master = form.querySelector("[data-bulk-select-all]");
    if (master) {
      master.checked = rows.length > 0 && selected === rows.length;
      master.indeterminate = selected > 0 && selected < rows.length;
    }
  }

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (!(target instanceof HTMLInputElement)) return;
    if (target.hasAttribute("data-bulk-select-all")) {
      var form = target.closest("[data-bulk-form]");
      if (!form) return;
      form.querySelectorAll("[data-bulk-row-checkbox]").forEach(function (cb) {
        cb.checked = target.checked;
      });
      syncBulkBar();
      return;
    }
    if (target.hasAttribute("data-bulk-row-checkbox")) {
      syncBulkBar();
    }
  });

  document.addEventListener("click", function (event) {
    var btn = event.target.closest("[data-bulk-clear]");
    if (!btn) return;
    var form = btn.closest("[data-bulk-form]");
    if (!form) return;
    form.querySelectorAll("[data-bulk-row-checkbox]").forEach(function (cb) {
      cb.checked = false;
    });
    syncBulkBar();
  });

  // Initial sync on page load (browser back-forward cache can restore
  // checkbox state — keep the bar consistent with the checkboxes).
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", syncBulkBar);
  } else {
    syncBulkBar();
  }

  // Typing into an auto-filled field makes it the user's own value.
  document.addEventListener("input", function (event) {
    var el = event.target;
    if (el && el.getAttribute && el.getAttribute("data-autofilled") === "1") {
      el.setAttribute("data-autofilled", "0");
    }
  });

  // -------- order item product picker --------
  // When a staff/contact picks a product from the dropdown on the order
  // detail page, pre-fill the description, unit, and unit_price inputs.
  // All three remain editable so the user can override per line.
  document.addEventListener("change", function (event) {
    var target = event.target;
    if (!(target instanceof HTMLSelectElement)) return;
    if (!target.hasAttribute("data-product-picker")) return;

    var option = target.options[target.selectedIndex];
    var descEl = document.getElementById("add-item-description");
    var unitEl = document.getElementById("add-item-unit");
    var priceEl = document.getElementById("add-item-price");

    var name = option.getAttribute("data-name") || "";
    var unit = option.getAttribute("data-unit") || "";
    var price = option.getAttribute("data-price") || "";

    // Overwrite what the *previous* pick filled in, but never what the
    // user typed: switching products used to keep the first product's
    // description and price.
    if (descEl && (!descEl.value || descEl.getAttribute("data-autofilled") === "1")) {
      descEl.value = name;
      descEl.setAttribute("data-autofilled", name ? "1" : "0");
    }
    if (unitEl) unitEl.value = unit || "ks";
    if (priceEl && (!priceEl.value || priceEl.getAttribute("data-autofilled") === "1")) {
      priceEl.value = price;
      priceEl.setAttribute("data-autofilled", price ? "1" : "0");
    }
  });

  // -------- public demo: show refused forms as disabled --------
  // ``<body data-demo-locked>`` (public demo only) lists the path patterns
  // the demo guard refuses (app.demo.guard). Such forms get their
  // controls disabled and a short note up front, rather than looking
  // editable until the visitor presses Save. The guard still refuses
  // them server-side; this is presentation only.
  (function lockDemoForms() {
    var body = document.body;
    var raw = body ? body.getAttribute("data-demo-locked") : null;
    if (!raw) return;
    var patterns;
    try {
      patterns = JSON.parse(raw).map(function (src) { return new RegExp(src); });
    } catch (e) {
      return;
    }
    var note = body.getAttribute("data-demo-locked-note") || "";
    var forms = document.querySelectorAll("form");
    Array.prototype.forEach.call(forms, function (form) {
      if ((form.getAttribute("method") || "get").toLowerCase() !== "post") return;
      var path;
      try {
        path = new URL(form.getAttribute("action") || "", window.location.href).pathname;
      } catch (e) {
        return;
      }
      if (!patterns.some(function (re) { return re.test(path); })) return;
      form.setAttribute("data-demo-locked-form", "1");
      form.classList.add("opacity-60");
      if (note) form.setAttribute("title", note);
      var controls = form.querySelectorAll("input, select, textarea, button");
      var hasFields = false;
      Array.prototype.forEach.call(controls, function (el) {
        if (el.type !== "hidden" && el.tagName !== "BUTTON") hasFields = true;
        el.disabled = true;
        if (el.tagName === "BUTTON") el.classList.add("cursor-not-allowed");
      });
      // A real form (fields to fill in) gets the note spelled out; a lone
      // inline button in a table row keeps just the tooltip.
      if (hasFields && note) {
        var p = document.createElement("p");
        p.className = "mt-2 text-xs font-medium text-amber-700 dark:text-amber-300";
        p.setAttribute("data-demo-locked-note", "1");
        p.textContent = note;
        form.appendChild(p);
      }
    });
  })();

  // -------- dismissible cards --------
  // ``data-dismissible="<key>"`` wraps a hint card; a ``data-dismiss``
  // button inside hides it and remembers that in localStorage, so the
  // card stays closed on the next visit (e.g. the demo "Where to start").
  (function dismissibleCards() {
    function stored(key) {
      try {
        return window.localStorage.getItem("dismissed:" + key) === "1";
      } catch (e) {
        return false;
      }
    }
    var cards = document.querySelectorAll("[data-dismissible]");
    Array.prototype.forEach.call(cards, function (card) {
      if (stored(card.getAttribute("data-dismissible"))) card.classList.add("hidden");
    });
    document.addEventListener("click", function (event) {
      var button = event.target.closest("[data-dismiss]");
      if (!button) return;
      var card = button.closest("[data-dismissible]");
      if (!card) return;
      event.preventDefault();
      card.classList.add("hidden");
      try {
        window.localStorage.setItem("dismissed:" + card.getAttribute("data-dismissible"), "1");
      } catch (e) {
        /* private mode: closes for this page view only */
      }
    });
  })();

  function onMediaChange(query, listener) {
    if (query.addEventListener) query.addEventListener("change", listener);
    else if (query.addListener) query.addListener(listener);
  }

  // Both theme buttons share the same preference, including after rotation.
  var toggles = document.querySelectorAll("[data-theme-toggle]");
  function updateTheme(mode) {
    applyTheme(mode);
    toggles.forEach(function (button) { renderThemeButton(button, mode); });
  }
  updateTheme(readTheme());
  toggles.forEach(function (button) {
    button.addEventListener("click", function () {
      var next = { system: "light", light: "dark", dark: "system" }[readTheme()];
      writeTheme(next);
      updateTheme(next);
    });
  });
  var preference = window.matchMedia("(prefers-color-scheme: dark)");
  function followSystem() {
    if (readTheme() === "system") applyTheme("system");
  }
  onMediaChange(preference, followSystem);

  var platform = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform;
  if (/^mac/i.test(platform)) {
    document.querySelectorAll("[data-open-palette] kbd").forEach(function (hint) {
      hint.textContent = "⌘K";
    });
  }

  (function navigation() {
    var nav = document.getElementById("site-nav");
    var drawer = document.getElementById("mobile-nav");
    var button = document.getElementById("nav-toggle");
    if (!nav || !drawer || !button) return;
    var header = nav.closest("header");
    function closeDrawer() {
      drawer.classList.add("hidden");
      button.setAttribute("aria-expanded", "false");
    }
    function remainingSpace() {
      var row = nav.parentElement;
      return row.getBoundingClientRect().right - parseFloat(getComputedStyle(row).paddingRight) -
        nav.getBoundingClientRect().right;
    }
    function fitNavigation() {
      header.removeAttribute("data-drawer");
      header.removeAttribute("data-compact");
      if (!nav.offsetWidth) return;
      var name = nav.querySelector("[data-user-name]");
      if (name && remainingSpace() < -0.5) {
        header.setAttribute("data-compact", "");
        name.style.removeProperty("--name-space");
        name.style.setProperty("--name-space", (name.getBoundingClientRect().width + remainingSpace()) + "px");
      }
      if (remainingSpace() < -0.5) header.setAttribute("data-drawer", "");
      else closeDrawer();
    }
    fitNavigation();
    window.addEventListener("resize", fitNavigation);
    document.addEventListener("click", function (event) {
      nav.querySelectorAll("[data-nav-dropdown][open]").forEach(function (menu) {
        if (!menu.contains(event.target)) menu.open = false;
      });
      if (!drawer.contains(event.target) && !button.contains(event.target)) closeDrawer();
    });
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || document.querySelector("#palette-root:not(.hidden)")) return;
      var menu = nav.querySelector("[data-nav-dropdown][open]");
      if (menu && nav.offsetWidth) {
        menu.open = false;
        menu.querySelector("summary").focus();
      } else if (drawer.offsetWidth) {
        closeDrawer();
        button.focus();
      }
    });
  })();

  // Reserve exactly the visible bar height, including wrapping and safe area.
  var bulkBar = document.querySelector("[data-bulk-bar]");
  if (bulkBar) {
    function reserveBarSpace() {
      document.documentElement.style.setProperty("--bulk-height", bulkBar.offsetHeight + "px");
    }
    if (window.ResizeObserver) new ResizeObserver(reserveBarSpace).observe(bulkBar);
    else {
      reserveBarSpace();
      window.addEventListener("resize", reserveBarSpace);
      document.addEventListener("change", reserveBarSpace);
      bulkBar.addEventListener("click", function () { requestAnimationFrame(reserveBarSpace); });
    }
  }

  // Keep a single list of older events, including when a tablet rotates.
  var olderActivity = document.querySelector("[data-older-activity]");
  if (olderActivity) {
    var wideDashboard = window.matchMedia("(min-width: 640px)");
    function fitActivity() {
      olderActivity.open = wideDashboard.matches;
      olderActivity.querySelector("summary").hidden = wideDashboard.matches;
    }
    fitActivity();
    onMediaChange(wideDashboard, fitActivity);
  }

  // Keep the page's scroll position and any fragment target intact.
  var stepper = document.querySelector("[data-stepper]");
  var currentStep = stepper && stepper.querySelector('[aria-current="step"]');
  if (currentStep) {
    function fadeEdges() {
      stepper.toggleAttribute("data-left", stepper.scrollLeft > 1);
      stepper.toggleAttribute("data-right",
        stepper.scrollLeft + stepper.clientWidth < stepper.scrollWidth - 1);
    }
    function centerStep() {
      stepper.scrollLeft = currentStep.offsetLeft + (currentStep.offsetWidth - stepper.clientWidth) / 2;
      fadeEdges();
    }
    centerStep();
    if (window.ResizeObserver) new ResizeObserver(centerStep).observe(stepper);
    else window.addEventListener("resize", centerStep);
    stepper.addEventListener("scroll", fadeEdges, { passive: true });
  }

  // Weeks run oldest to newest. Let the reader scroll back from the latest.
  var slaGrid = document.querySelector("[data-sla-grid]");
  if (slaGrid) slaGrid.scrollLeft = slaGrid.scrollWidth;
})();
