import { WorkflowController } from "./final/workflow-controller.js";
import { getCapabilities } from "./final/state-machine.js";
import { initHistoryPage } from "./pages/history.js";
import { initHomePage } from "./pages/home.js";
import { initSettingsPage } from "./pages/settings.js";
import { initTheme } from "./ui/theme.js";
import { showToast } from "./ui/toast.js";

function notifyAppReady(page, status = "ready") {
  if (!window.ReactNativeWebView?.postMessage) return;
  window.requestAnimationFrame(() => {
    window.requestAnimationFrame(() => {
      window.ReactNativeWebView.postMessage(JSON.stringify({
        protocol: "trafik-yz-app-shell-v1",
        type: "route-ready",
        page,
        status
      }));
    });
  });
}

async function init() {
  document.documentElement.classList.add("page-ready");
  initTheme();

  const controller = new WorkflowController();
  try {
    await controller.init();
    const page = document.documentElement.dataset.page;
    const capabilities = getCapabilities(controller.getState());

    if (page !== "home" && !capabilities.isVerified) {
      window.location.replace("home.html");
      return;
    }

    if (page === "home") initHomePage(controller);
    if (page === "history") initHistoryPage(controller);
    if (page === "settings") initSettingsPage(controller);

    window.addEventListener("pagehide", () => controller.dispose(), { once: true });
    notifyAppReady(page);
  } catch (error) {
    showToast("Uygulama başlatılamadı", error?.message || "Beklenmeyen bir başlangıç hatası oluştu.");
    controller.addTrace({
      stage: "system",
      event: "Uygulama başlangıç hatası",
      message: error?.message || "Beklenmeyen hata",
      tone: "danger"
    });
    notifyAppReady(document.documentElement.dataset.page, "error");
  }
}

document.addEventListener("DOMContentLoaded", init);
