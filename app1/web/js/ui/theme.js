import { STORAGE_KEYS } from "../config.js";

export function setTheme(theme) {
  const nextTheme = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = nextTheme;
  localStorage.setItem(STORAGE_KEYS.theme, nextTheme);
  document.querySelectorAll("#themeToggle .material-symbols-outlined").forEach((icon) => {
    icon.textContent = nextTheme === "dark" ? "light_mode" : "dark_mode";
  });
  document.querySelectorAll("#themeSettingToggle").forEach((input) => {
    input.checked = nextTheme === "dark";
  });
}

export function initTheme() {
  setTheme(localStorage.getItem(STORAGE_KEYS.theme) || "light");
  document.querySelectorAll("#themeToggle").forEach((button) => {
    button.addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
  });
}
