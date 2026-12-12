"use strict";

(() => {
  const storageKey = "gotc-preview-theme";
  const saved = localStorage.getItem(storageKey);
  const theme = saved === "light" || saved === "dark" ? saved : "system";
  document.documentElement.dataset.theme = theme;

  document.addEventListener("DOMContentLoaded", () => {
    const control = document.querySelector("#theme");
    control.value = theme;
    control.addEventListener("change", () => {
      document.documentElement.dataset.theme = control.value;
      localStorage.setItem(storageKey, control.value);
    });
  });
})();
