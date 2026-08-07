import { getConfig } from "../config.js";
import { LiveFinalService } from "./live-final-service.js";
import { MockFinalService } from "./mock-final-service.js";
import { PrototypeFinalService } from "./prototype-final-service.js";

export function getFinalService(config = getConfig()) {
  if (config.mode === "live") return LiveFinalService;
  if (config.mode === "prototype") return PrototypeFinalService;
  return MockFinalService;
}
