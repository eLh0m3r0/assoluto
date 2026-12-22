// Typed text survives an expired session (audit 2026-12-22, F-UX-006).
//
// Submitting a form after the session ran out ends on the sign-in page and
// the text used to be gone, although the page says to submit it again. The
// form's fields are kept in sessionStorage (this tab only) at the moment of
// submit and put back when the same person returns to the same page through
// that sign-in. In every other case the copy is deleted on the next page.
//
// Never stored: password, hidden and file fields, anything whose name looks
// like a secret, and forms containing a password field at all.

(function () {
  "use strict";

  var KEY = "assoluto:form-draft";
  var MAX_AGE_MS = 30 * 60 * 1000;
  var TEXT_TYPES = ["text", "search", "email", "tel", "url", "number", "date", "time"];
  var SECRET_NAME = /pass|token|secret|csrf|otp/i;

  // Who is signed in on this page; empty on public pages.
  var script = document.currentScript;
  var owner = (script && script.getAttribute("data-owner")) || "";
  // Set by the server when a form hit an expired session. Not read from the
  // address: app.js removes one-time notices from it before this runs.
  var expired = !!(script && script.getAttribute("data-expired"));

  function read() {
    try {
      return JSON.parse(window.sessionStorage.getItem(KEY) || "null");
    } catch (e) {
      return null;
    }
  }
  function write(value) {
    try {
      if (value === null) window.sessionStorage.removeItem(KEY);
      else window.sessionStorage.setItem(KEY, JSON.stringify(value));
    } catch (e) {
      /* storage full or blocked: the old behaviour, nothing worse */
    }
  }

  function actionPath(form) {
    try {
      return new URL(form.getAttribute("action") || "", window.location.href).pathname;
    } catch (e) {
      return "";
    }
  }
  // The n-th form with this action on the page (item rows repeat theirs).
  function sameForms(path) {
    return Array.prototype.filter.call(document.forms, function (f) {
      return actionPath(f) === path;
    });
  }

  function kindOf(el) {
    if (!el.name || el.disabled || SECRET_NAME.test(el.name)) return "";
    if (el.tagName === "TEXTAREA") return "text";
    if (el.tagName === "SELECT") return el.multiple ? "" : "text";
    if (el.tagName !== "INPUT") return "";
    if (el.type === "checkbox" || el.type === "radio") return "check";
    return TEXT_TYPES.indexOf(el.type) >= 0 ? "text" : "";
  }

  // On window, so it runs after the handlers that may cancel the submit.
  window.addEventListener("submit", function (event) {
    var form = event.target;
    if (event.defaultPrevented || !(form instanceof HTMLFormElement)) return;
    if ((form.method || "").toLowerCase() !== "post") return;
    var path = actionPath(form);
    if (path === "/auth/logout" || path === "/platform/logout") {
      write(null);
      return;
    }
    if (!owner || form.querySelector("input[type=password]")) return;
    // Saves on its own when changed and has no visible button: a restored
    // choice would look stored without being so.
    if (form.querySelector("[data-submit-on-change]")) return;
    var fields = [];
    var typed = false;
    Array.prototype.forEach.call(form.elements, function (el, i) {
      var kind = kindOf(el);
      if (!kind) return;
      if (kind === "text" && el.value) typed = true;
      fields.push({ i: i, name: el.name, kind: kind, value: el.value, checked: !!el.checked });
    });
    if (!typed) return;
    write({
      owner: owner,
      page: window.location.pathname,
      action: path,
      index: sameForms(path).indexOf(form),
      at: Date.now(),
      fields: fields,
      viaLogin: false,
    });
  });

  function restore(draft) {
    var form = sameForms(draft.action)[draft.index];
    if (!form) return;
    draft.fields.forEach(function (f) {
      var el = form.elements[f.i];
      if (!el || el.name !== f.name || kindOf(el) !== f.kind) return;
      if (f.kind === "check") {
        // Matters for "Internal": the text must not come back as public.
        if (el.value === f.value) el.checked = f.checked;
      } else {
        el.value = f.value;
      }
    });
  }

  function onLoad() {
    var draft = read();
    if (!draft) return;
    if (!draft.at || Date.now() - draft.at > MAX_AGE_MS) {
      write(null);
      return;
    }
    if (window.location.pathname === "/auth/login") {
      if (expired) {
        draft.viaLogin = true;
        write(draft);
      }
      return;
    }
    if (!owner && window.location.pathname.indexOf("/auth/") === 0) return;
    write(null);
    if (draft.viaLogin && draft.owner === owner && draft.page === window.location.pathname) {
      restore(draft);
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", onLoad);
  } else {
    onLoad();
  }
})();
