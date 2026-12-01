/**
 * The run that is active for the current async call chain.
 */

import { AsyncLocalStorage } from "node:async_hooks";

import type { RunManager } from "./run-manager.js";

export const activeRunStorage = new AsyncLocalStorage<RunManager>();

/** Get the currently active RunManager (if inside a guarded function). */
export function getActiveRun(): RunManager | null {
  return activeRunStorage.getStore() ?? null;
}
