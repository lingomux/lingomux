"use strict";

(function exposePreferences(global) {
  const DIRECTION_KEY = "lingomux-direction";

  function readDirection(browser) {
    try {
      const saved = browser.localStorage.getItem(DIRECTION_KEY);
      return ["ltr", "rtl"].includes(saved) ? saved : "ltr";
    } catch {
      return "ltr";
    }
  }

  function writeDirection(browser, direction) {
    if (!["ltr", "rtl"].includes(direction)) return false;
    try {
      browser.localStorage.setItem(DIRECTION_KEY, direction);
      return true;
    } catch {
      return false;
    }
  }

  global.LingoMuxPreferences = Object.freeze({readDirection, writeDirection});
})(window);
