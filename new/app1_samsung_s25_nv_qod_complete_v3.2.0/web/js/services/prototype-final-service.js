import { getConfig } from "../config.js";
import { LiveFinalService } from "./live-final-service.js";
import { MockFinalService } from "./mock-final-service.js";

export const PrototypeFinalService = Object.freeze({
  ...MockFinalService,
  mode: "prototype",
  async createQodSession(options) {
    const response = await MockFinalService.createQodSession(options);
    if (getConfig().prototypeQodResult === "failure") {
      const error = new Error("Cihaz provası için QoD başarısızlığı simüle edildi.");
      error.code = "PROTOTYPE_QOD_FAILURE";
      error.status = 503;
      throw error;
    }
    return response;
  },
  resolveHlsVariant: LiveFinalService.resolveHlsVariant,
  startRecording: LiveFinalService.startRecording,
  getRecording: LiveFinalService.getRecording,
  cleanupRun: LiveFinalService.cleanupRun,
  prepareLifeboxArchive: LiveFinalService.prepareLifeboxArchive,
  shareArchive: LiveFinalService.shareArchive,
  getPlaybackSource: LiveFinalService.getPlaybackSource
});
