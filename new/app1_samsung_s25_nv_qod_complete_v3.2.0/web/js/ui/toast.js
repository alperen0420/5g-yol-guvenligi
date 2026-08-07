export function showToast(title, copy) {
  const toast = document.getElementById("toast");
  if (!toast) return;
  const titleEl = toast.querySelector(".toast-title");
  const copyEl = toast.querySelector(".toast-copy");
  if (titleEl) titleEl.textContent = title;
  if (copyEl) copyEl.textContent = copy;
  toast.classList.add("show");
  window.clearTimeout(showToast.timeout);
  showToast.timeout = window.setTimeout(() => toast.classList.remove("show"), 2600);
}
