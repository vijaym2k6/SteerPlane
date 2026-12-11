/**
 * SteerPlane SDK — Run Manager
 *
 * Orchestrates the full run lifecycle:
 * start → logStep → detectLoop → checkCost → end
 */

import { SteerPlaneClient } from "./client.js";
import { LoopDetector } from "./loop-detector.js";
import { CostTracker, type StepCost } from "./cost-tracker.js";
import { PolicyEngine, type PolicyEngineOptions } from "./policy-engine.js";
import { generateRunId, formatCost, formatDuration, formatLimit } from "./utils.js";
import {
  LoopDetectedError,
  CostLimitExceeded,
  StepLimitExceeded,
  RunTerminatedError,
  PolicyViolationError,
} from "./errors.js";

export interface LogStepOptions {
  /** Action name (e.g., 'search_web', 'call_llm'). */
  action: string;
  /** Total tokens (if not split into input/output). */
  tokens?: number;
  /** Input/prompt tokens. */
  inputTokens?: number;
  /** Output/completion tokens. */
  outputTokens?: number;
  /** Explicit cost override in USD (skips calculation). */
  cost?: number;
  /** Step latency in milliseconds. */
  latencyMs?: number;
  /** Step status. */
  status?: string;
  /** Error message if step failed. */
  error?: string;
  /** Additional metadata. */
  metadata?: Record<string, unknown>;
  /** Model name for cost calculation. */
  model?: string;
  /**
   * Check the action against the policy rules. Default true. Pass false when
   * `checkBeforeStep(action)` already checked it, so rate limits count once.
   */
  checkPolicy?: boolean;
  /** Feed this step to the loop detector. Default true. */
  loopCheck?: boolean;
}

export interface RunManagerOptions {
  agentName?: string;
  runId?: string;
  maxCostUsd?: number;
  maxSteps?: number;
  maxRuntimeSec?: number;
  loopWindowSize?: number;
  /** Back-to-back repeats of a pattern of 2+ actions that count as a loop (default 2). */
  loopMinRepetitions?: number;
  model?: string;
  apiUrl?: string;
  apiKey?: string;
  logToConsole?: boolean;
  /** Policy engine configuration for action control. */
  policy?: PolicyEngineOptions;
  enforcement?: "kill" | "alert";
  alertThreshold?: number;
  alertTimeoutSec?: number;
  alertChannels?: string[];
  alertEmail?: string;
  alertWebhookUrl?: string;
  /**
   * Set false to stop loop detection from ending the run (for example, an agent
   * that calls one tool over a long list). Cost, step, runtime and policy limits
   * still apply. Default true.
   */
  detectLoops?: boolean;
  /**
   * While the run is live and the API is reachable, check this often (seconds)
   * whether it was ended from outside (`steerplane runs kill`). A live model
   * stream is then cut and the next call refused. Default 2; 0 turns it off.
   */
  killCheckIntervalSec?: number;
  /** Called with the run when it is ended from outside. */
  onKill?: (run: RunManager) => void;
}

export class RunManager {
  public readonly agentName: string;
  public readonly runId: string;
  public maxSteps: number;
  public maxRuntimeSec: number;
  public readonly logToConsole: boolean;
  public readonly enforcement: "kill" | "alert";
  public readonly alertThreshold: number;
  public readonly alertTimeoutSec: number;
  public readonly alertChannels: string[];
  public readonly alertEmail?: string;
  public readonly alertWebhookUrl?: string;
  public readonly detectLoops: boolean;

  public readonly client: SteerPlaneClient;
  public readonly loopDetector: LoopDetector;
  public readonly costTracker: CostTracker;
  public readonly policyEngine: PolicyEngine;
  /** Policies saved on the server (dashboard / REST), loaded in start(). */
  public serverPolicies: Array<[string, PolicyEngine]> = [];
  private readonly approvalCallback: PolicyEngineOptions["approvalCallback"];

  /** Set by guard(): openai/anthropic calls inside the run are tracked. */
  public autoInstrument: boolean = false;
  /** Set by guard(): tool calls found by auto tracking feed the loop detector. */
  public autoLoopCheck: boolean = false;

  public status: string = "pending";
  public startTime: number = 0;
  public endTime: number = 0;
  public stepCount: number = 0;

  private terminated: boolean = false;
  /** Set when the API reports this run was ended from outside. */
  private remoteTerminationReason: string | null = null;
  private terminationReason: string | null = null;
  public readonly killCheckIntervalSec: number;
  private readonly onKill?: (run: RunManager) => void;
  private killTimer: ReturnType<typeof setInterval> | null = null;
  /** Tool calls the model asked for and that were checked then (not yet run). */
  public pendingTools = new Map<string, number>();

  constructor(opts: RunManagerOptions = {}) {
    this.agentName = opts.agentName ?? "default_agent";
    this.runId = opts.runId ?? generateRunId();
    this.maxSteps = opts.maxSteps ?? 200;
    this.maxRuntimeSec = opts.maxRuntimeSec ?? 3600;
    this.logToConsole = opts.logToConsole ?? true;
    this.enforcement = opts.enforcement ?? "kill";
    this.alertThreshold = Math.min(Math.max(opts.alertThreshold ?? 0.8, 0), 1);
    this.alertTimeoutSec = Math.max(opts.alertTimeoutSec ?? 1800, 1);
    this.alertChannels = [...(opts.alertChannels ?? [])];
    this.alertEmail = opts.alertEmail;
    this.alertWebhookUrl = opts.alertWebhookUrl;
    this.detectLoops = opts.detectLoops ?? true;
    this.killCheckIntervalSec = Math.max(opts.killCheckIntervalSec ?? 2, 0);
    this.onKill = opts.onKill;

    this.client = new SteerPlaneClient(opts.apiUrl, opts.apiKey);
    this.loopDetector = new LoopDetector(
      opts.loopWindowSize ?? 8,
      Math.max(2, Math.trunc(opts.loopMinRepetitions ?? 2)),
    );
    this.costTracker = new CostTracker(opts.maxCostUsd ?? 50.0, opts.model ?? "default");
    this.policyEngine = new PolicyEngine(opts.policy);
    this.approvalCallback = opts.policy?.approvalCallback;
  }

  /** Start the run. Call this before logging any steps. */
  async start(): Promise<void> {
    this.status = "running";
    this.startTime = Date.now() / 1000;

    if (this.logToConsole) {
      console.log(`\n🚀 SteerPlane | Run Started`);
      console.log(`   Run ID:  ${this.runId}`);
      console.log(`   Agent:   ${this.agentName}`);
      console.log(
        `   Limits:  $${this.costTracker.maxCostUsd} cost / ${this.maxSteps} steps`
      );
      if (this.enforcement === "alert") {
        console.log(
          `   Mode:    alert @ ${Math.round(this.alertThreshold * 100)}% (${this.alertTimeoutSec}s timeout)`
        );
      }
      console.log(`   ${"─".repeat(45)}`);
    }

    await this.client.startRun(
      this.runId,
      this.agentName,
      this.costTracker.maxCostUsd,
      this.maxSteps
    );
    await this.loadServerPolicies();
    this.startKillWatch();
  }

  /** Fetch active dashboard/REST policies. Without the API, code rules only. */
  private async loadServerPolicies(): Promise<void> {
    const loaded: Array<[string, PolicyEngine]> = [];
    for (const p of (await this.client.getPolicies()) ?? []) {
      if (!p || typeof p !== "object") continue;
      const rateLimits = (p.rate_limits ?? []).filter(
        (r) =>
          r &&
          typeof r.pattern === "string" &&
          Number.isFinite(Number(r.max_count)) &&
          Number.isFinite(Number(r.window_seconds))
      );
      const engine = new PolicyEngine({
        allowedActions: [...(p.allowed_actions ?? [])],
        deniedActions: [...(p.denied_actions ?? [])],
        rateLimits: rateLimits.map((r) => ({
          pattern: r.pattern,
          max_count: Number(r.max_count),
          window_seconds: Number(r.window_seconds),
        })),
        requireApproval: [...(p.require_approval ?? [])],
        approvalCallback: this.approvalCallback,
      });
      if (engine.hasRules) loaded.push([String(p.name ?? p.id ?? "server"), engine]);
    }
    this.serverPolicies = loaded;
    if (loaded.length > 0 && this.logToConsole) {
      console.log(`   Server policies: ${loaded.map(([n]) => n).join(", ")}`);
    }
  }

  /**
   * Log a step and run all guard checks.
   *
   * @throws {LoopDetectedError} If a loop pattern is detected.
   * @throws {CostLimitExceeded} If cost exceeds the limit.
   * @throws {StepLimitExceeded} If steps exceed the limit.
   * @throws {RunTerminatedError} If the run was already terminated.
   */
  /** True once the run was stopped by a limit, a policy or from outside. */
  get isTerminated(): boolean {
    return this.terminated;
  }

  /**
   * Throw if the next step must not start. Records nothing.
   *
   * Call it before a model call or tool call, so a run that has used up its
   * budget is refused before the call happens rather than after it.
   *
   * @param action If given, checked against the policy rules. Rate limits count
   *   this check, so pass `checkPolicy: false` to `logStep` for the same action.
   * @param metadata Passed to the policy approval callback.
   */
  async checkBeforeStep(action?: string, metadata?: Record<string, unknown>): Promise<void> {
    const stopped = this.stoppedError();
    if (stopped) {
      await this.end("terminated", this.terminationReason ?? undefined);
      throw stopped;
    }
    if (action) await this.checkPolicies(action, metadata);
    const limit = this.limitError(action);
    if (limit) {
      await this.end("terminated", this.terminationReason ?? undefined);
      throw limit;
    }
  }

  /**
   * Synchronous version of `checkBeforeStep()` without the policy check, for
   * callers that must decide before starting a request. Returns the error to
   * throw (the run is then marked terminated), or null.
   */
  blockedBeforeStep(action?: string): Error | null {
    const err = this.stoppedError() ?? this.limitError(action);
    if (err) void this.end("terminated", this.terminationReason ?? undefined);
    return err;
  }

  private stoppedError(): Error | null {
    if (this.terminated) {
      return new RunTerminatedError(this.runId, this.terminationReason ?? "Run terminated");
    }
    if (this.remoteTerminationReason) {
      this.markTerminated(this.remoteTerminationReason);
      return new RunTerminatedError(this.runId, this.remoteTerminationReason);
    }
    return null;
  }

  private limitError(action?: string): Error | null {
    // Alert mode pauses for approval in logStep, once the limit has been met.
    if (this.usesAlertMode()) return null;
    const blocked = action ?? "next step";
    const nextStep = this.stepCount + 1;
    if (nextStep > this.maxSteps) {
      this.markTerminated("step_limit_exceeded");
      return new StepLimitExceeded(nextStep, this.maxSteps);
    }
    const elapsed = Date.now() / 1000 - this.startTime;
    if (this.startTime > 0 && elapsed > this.maxRuntimeSec) {
      this.markTerminated("runtime_limit_exceeded");
      return new RunTerminatedError(
        this.runId,
        `Runtime exceeded: ${formatDuration(elapsed)} > ${formatDuration(this.maxRuntimeSec)}. ` +
          `Refused '${blocked}' before it started.`
      );
    }
    const total = this.costTracker.totalCost;
    const max = this.costTracker.maxCostUsd;
    if (total >= max) {
      this.markTerminated("cost_limit_exceeded");
      return new CostLimitExceeded(total, max);
    }
    return null;
  }

  private markTerminated(reason: string): void {
    this.terminated = true;
    this.terminationReason = reason;
  }

  private async checkPolicies(action: string, metadata?: Record<string, unknown>): Promise<void> {
    const engines: Array<[string, PolicyEngine]> = [];
    if (this.policyEngine.hasRules) engines.push(["code", this.policyEngine]);
    engines.push(...this.serverPolicies);
    for (const [source, engine] of engines) {
      try {
        await engine.check(action, metadata);
      } catch (err) {
        if (err instanceof PolicyViolationError) {
          const rule = source === "code" ? err.rule : `${err.rule} (server policy '${source}')`;
          await this.terminate(`policy:${rule}`);
          if (source !== "code") throw new PolicyViolationError(err.action, rule, err.reason);
        }
        throw err;
      }
    }
  }

  async logStep(opts: LogStepOptions): Promise<StepCost> {
    if (this.terminated) {
      throw new RunTerminatedError(
        this.runId,
        this.terminationReason ?? "Run terminated"
      );
    }

    // Ended from outside (`steerplane runs kill`), reported on an earlier step.
    if (this.remoteTerminationReason) {
      const reason = this.remoteTerminationReason;
      await this.terminate(reason);
      throw new RunTerminatedError(this.runId, reason);
    }

    // 0. Policy check (before any counters are updated)
    if (opts.checkPolicy !== false) await this.checkPolicies(opts.action, opts.metadata);

    // Check step limit
    this.stepCount++;
    if (this.stepCount > this.maxSteps) {
      if (this.usesAlertMode()) {
        await this.pauseForLimit({
          approvalType: "step_limit",
          action: opts.action,
          currentValue: this.stepCount,
          limitValue: this.maxSteps,
          unit: "steps",
          message:
            `Run '${this.agentName}' hit its step limit ` +
            `(${this.stepCount}/${this.maxSteps}). Approve to extend and continue.`,
          metadata: {
            blocked_action: opts.action,
            current_steps: this.stepCount,
            max_steps: this.maxSteps,
          },
        });
      } else {
        await this.terminate("step_limit_exceeded");
        throw new StepLimitExceeded(this.stepCount, this.maxSteps);
      }
    }

    // Check runtime limit
    const elapsed = Date.now() / 1000 - this.startTime;
    if (elapsed > this.maxRuntimeSec) {
      if (this.usesAlertMode()) {
        await this.pauseForLimit({
          approvalType: "runtime_limit",
          action: opts.action,
          currentValue: elapsed,
          limitValue: this.maxRuntimeSec,
          unit: "seconds",
          message:
            `Run '${this.agentName}' exceeded its runtime limit ` +
            `(${formatDuration(elapsed)} > ${formatDuration(this.maxRuntimeSec)}). ` +
            `Approve to continue or let it terminate.`,
          metadata: {
            blocked_action: opts.action,
            elapsed_seconds: elapsed,
            max_runtime_seconds: this.maxRuntimeSec,
          },
        });
      } else {
        await this.terminate("runtime_limit_exceeded");
        throw new RunTerminatedError(
          this.runId,
          `Runtime exceeded: ${formatDuration(elapsed)} > ${formatDuration(this.maxRuntimeSec)}`
        );
      }
    }

    // Calculate cost
    const totalTokens =
      opts.tokens ?? (opts.inputTokens ?? 0) + (opts.outputTokens ?? 0);
    const stepCost = this.costTracker.calculateStepCost({
      inputTokens: opts.inputTokens ?? 0,
      outputTokens: opts.outputTokens ?? 0,
      totalTokens,
      model: opts.model,
      costOverride: opts.cost,
    });

    // Console output
    if (this.logToConsole) {
      const icon = (opts.status ?? "completed") === "completed" ? "✅" : "❌";
      console.log(
        `   ${icon} Step ${this.stepCount}: ${opts.action} ` +
          `| ${totalTokens} tokens | ${formatCost(stepCost.costUsd)} ` +
          `| ${(opts.latencyMs ?? 0).toFixed(0)}ms`
      );
    }

    // Report to API (don't await — fire and forget for performance).
    // If the API says the run was ended from outside, the next step stops.
    void this.client.logStep({
      runId: this.runId,
      stepNumber: this.stepCount,
      action: opts.action,
      tokens: totalTokens,
      costUsd: stepCost.costUsd,
      latencyMs: opts.latencyMs ?? 0,
      status: opts.status ?? "completed",
      error: opts.error,
      metadata: opts.metadata,
    }).then((res) => {
      const r = res as { terminated?: boolean; detail?: string } | null;
      if (r && r.terminated) {
        this.remoteTerminationReason = r.detail ?? "Run terminated from the server";
      }
    });

    // === GUARD CHECKS ===

    // 1. Cost limit check
    try {
      this.costTracker.addStep(stepCost);
    } catch (err) {
      if (err instanceof CostLimitExceeded) {
        if (this.usesAlertMode()) {
          await this.pauseForLimit({
            approvalType: "cost_limit",
            action: opts.action,
            currentValue: err.currentCost,
            limitValue: err.maxCost,
            unit: "usd",
            message:
              `Run '${this.agentName}' exceeded its cost limit ` +
              `($${err.currentCost.toFixed(4)} > ${formatLimit(err.maxCost)}). ` +
              `Approve to extend and continue or let it terminate.`,
            metadata: {
              blocked_action: opts.action,
              current_cost: err.currentCost,
              max_cost: err.maxCost,
              step_number: this.stepCount,
            },
          });
        } else {
          await this.terminate("cost_limit_exceeded");
          throw err;
        }
      }
    }

    // 2. Loop detection (skipped entirely when detectLoops is false)
    const result =
      this.detectLoops && opts.loopCheck !== false
        ? this.loopDetector.recordAction(opts.action)
        : null;
    if (result && result.loopDetected) {
      await this.terminate("loop_detected");
      throw new LoopDetectedError(result.pattern, result.windowSize);
    }

    await this.checkAlertThresholds(opts.action);

    return stepCost;
  }

  private startKillWatch(): void {
    if (!this.killCheckIntervalSec || !this.client.isConnected) return;
    let busy = false;
    this.killTimer = setInterval(async () => {
      if (busy || this.status !== "running" || this.terminated) return;
      busy = true;
      try {
        const data = (await this.client.getRun(this.runId)) as { status?: string; error?: string } | null;
        if (data && data.status === "terminated" && !this.terminated) {
          const reason = String(data.error || "Run terminated from the server");
          this.remoteTerminationReason = reason;
          await this.terminate(reason);
          if (this.logToConsole) console.log(`\n⛔ SteerPlane | Run ended from outside: ${reason}`);
          try {
            this.onKill?.(this);
          } catch (e) {
            console.warn(`[WARN] onKill callback failed: ${e}`);
          }
        }
      } catch {
        /* the next check tries again */
      } finally {
        busy = false;
      }
    }, this.killCheckIntervalSec * 1000);
    // Never keep the process alive just for this check.
    (this.killTimer as { unref?: () => void }).unref?.();
  }

  /** Why the run was ended, in words (null while it runs). */
  get terminationMessage(): string | null {
    return this.terminated ? this.terminationReason : null;
  }

  /** True when limits pause for a person instead of ending the run. */
  get alertMode(): boolean {
    return this.enforcement === "alert";
  }

  /** End the run and report final status. */
  async end(status?: string, error?: string): Promise<void> {
    if (this.killTimer) {
      clearInterval(this.killTimer);
      this.killTimer = null;
    }
    if (["completed", "failed", "terminated"].includes(this.status)) {
      return; // Already ended
    }

    this.endTime = Date.now() / 1000;
    this.status = status ?? (this.terminated ? "terminated" : "completed");
    const duration = this.endTime - this.startTime;

    if (this.logToConsole) {
      console.log(`   ${"─".repeat(45)}`);
      const icons: Record<string, string> = {
        completed: "✅",
        failed: "❌",
        terminated: "⛔",
      };
      const icon = icons[this.status] ?? "⬜";
      console.log(`\n${icon} SteerPlane | Run ${this.status.toUpperCase()}`);
      console.log(`   Run ID:     ${this.runId}`);
      console.log(`   Steps:      ${this.stepCount}`);
      console.log(`   Cost:       ${formatCost(this.costTracker.totalCost)}`);
      console.log(`   Tokens:     ${this.costTracker.totalTokens.toLocaleString()}`);
      console.log(`   Duration:   ${formatDuration(duration)}`);
      if (error) console.log(`   Error:      ${error}`);
      console.log();
    }

    await this.client.endRun(
      this.runId,
      this.status,
      this.costTracker.totalCost,
      this.stepCount,
      error
    );
  }

  /** Get a short summary string. */
  summary(): string {
    const duration = ((this.endTime || Date.now() / 1000) - this.startTime);
    return (
      `${this.stepCount} steps | ` +
      `${formatCost(this.costTracker.totalCost)} | ` +
      `${formatDuration(duration)} | ` +
      `${this.status}`
    );
  }

  private async terminate(reason: string): Promise<void> {
    this.terminated = true;
    this.terminationReason = reason;
    await this.end("terminated", reason);
  }

  private usesAlertMode(): boolean {
    return this.enforcement === "alert";
  }

  private async checkAlertThresholds(action: string): Promise<void> {
    if (!this.usesAlertMode()) {
      return;
    }

    if (
      this.costTracker.maxCostUsd > 0 &&
      this.costTracker.totalCost >= this.costTracker.maxCostUsd * this.alertThreshold
    ) {
      await this.pauseForLimit({
        approvalType: "cost_limit",
        action,
        currentValue: this.costTracker.totalCost,
        limitValue: this.costTracker.maxCostUsd,
        unit: "usd",
        message:
          `Run '${this.agentName}' has crossed ${Math.round(this.alertThreshold * 100)}% ` +
          `of its cost budget ($${this.costTracker.totalCost.toFixed(4)}/${formatLimit(this.costTracker.maxCostUsd)}). ` +
          `Approve to continue or let it terminate on timeout.`,
        metadata: {
          blocked_action: action,
          current_cost: this.costTracker.totalCost,
          max_cost: this.costTracker.maxCostUsd,
          step_number: this.stepCount,
          threshold: this.alertThreshold,
        },
      });
      return;
    }

    const elapsed = Date.now() / 1000 - this.startTime;
    if (
      this.maxRuntimeSec > 0 &&
      elapsed >= this.maxRuntimeSec * this.alertThreshold
    ) {
      await this.pauseForLimit({
        approvalType: "runtime_limit",
        action,
        currentValue: elapsed,
        limitValue: this.maxRuntimeSec,
        unit: "seconds",
        message:
          `Run '${this.agentName}' has crossed ${Math.round(this.alertThreshold * 100)}% ` +
          `of its runtime budget (${formatDuration(elapsed)}/${formatDuration(this.maxRuntimeSec)}). ` +
          `Approve to continue or let it terminate on timeout.`,
        metadata: {
          blocked_action: action,
          elapsed_seconds: elapsed,
          max_runtime_seconds: this.maxRuntimeSec,
          step_number: this.stepCount,
          threshold: this.alertThreshold,
        },
      });
      return;
    }

    if (
      this.maxSteps > 0 &&
      this.stepCount >= this.maxSteps * this.alertThreshold
    ) {
      await this.pauseForLimit({
        approvalType: "step_limit",
        action,
        currentValue: this.stepCount,
        limitValue: this.maxSteps,
        unit: "steps",
        message:
          `Run '${this.agentName}' has crossed ${Math.round(this.alertThreshold * 100)}% ` +
          `of its step budget (${this.stepCount}/${this.maxSteps}). ` +
          `Approve to continue or let it terminate on timeout.`,
        metadata: {
          blocked_action: action,
          current_steps: this.stepCount,
          max_steps: this.maxSteps,
          step_number: this.stepCount,
          threshold: this.alertThreshold,
        },
      });
    }
  }

  private async pauseForLimit(opts: {
    approvalType: string;
    action: string;
    currentValue: number;
    limitValue: number;
    unit: string;
    message: string;
    metadata?: Record<string, unknown>;
  }): Promise<void> {
    if (!this.client.isConnected) {
      await this.terminate("alert_mode_unavailable");
      throw new RunTerminatedError(
        this.runId,
        "Alert mode requires a reachable SteerPlane API but the API is offline"
      );
    }

    const approval = await this.client.requestApproval({
      run_id: this.runId,
      agent_name: this.agentName,
      approval_type: opts.approvalType,
      current_value: opts.currentValue,
      limit_value: opts.limitValue,
      unit: opts.unit,
      message: opts.message,
      timeout_sec: this.alertTimeoutSec,
      channels: this.alertChannels,
      alert_email: this.alertEmail ?? null,
      alert_webhook_url: this.alertWebhookUrl ?? null,
      metadata: opts.metadata ?? {},
    });

    if (!approval || typeof approval.id !== "string") {
      await this.terminate("approval_request_failed");
      throw new RunTerminatedError(
        this.runId,
        "Could not create a SteerPlane approval request"
      );
    }

    this.status = "awaiting_approval";

    if (this.logToConsole) {
      console.log(
        `   🔔 Approval requested for ${opts.approvalType.replace(/_/g, " ")} ` +
          `(${opts.currentValue.toFixed(4)} ${opts.unit} / ${opts.limitValue.toFixed(4)} ${opts.unit})`
      );
      console.log(`      Waiting up to ${this.alertTimeoutSec}s for continue/kill...`);
    }

    const deadline = Date.now() + (this.alertTimeoutSec + 1) * 1000;
    while (Date.now() <= deadline) {
      await new Promise((resolve) => setTimeout(resolve, 5000));
      const latest = await this.client.getApproval(approval.id);
      if (!latest || typeof latest.status !== "string") {
        continue;
      }

      const latestStatus = latest.status.toLowerCase();
      if (latestStatus === "pending") {
        continue;
      }

      if (latestStatus === "approved") {
        this.applyApprovalResolution(
          opts.approvalType,
          (latest.resolution_json ?? {}) as Record<string, unknown>
        );
        this.status = "running";
        return;
      }

      const resolution =
        (latest.resolution_json ?? null) as Record<string, unknown> | null;
      const message =
        latest.resolution_note ??
        (typeof resolution?.reason === "string" ? resolution.reason : null) ??
        latest.message ??
        `Approval ${latestStatus}`;
      await this.terminate(latestStatus === "denied" ? "approval_denied" : "alert_timeout");
      throw new RunTerminatedError(this.runId, String(message));
    }

    await this.terminate("alert_timeout");
    throw new RunTerminatedError(
      this.runId,
      `Approval timed out while waiting for ${opts.approvalType.replace(/_/g, " ")} continuation`
    );
  }

  private applyApprovalResolution(
    approvalType: string,
    resolution: Record<string, unknown>
  ): void {
    const nextLimit = typeof resolution.new_limit === "number"
      ? resolution.new_limit
      : null;
    if (nextLimit === null) {
      return;
    }

    if (approvalType === "cost_limit") {
      this.costTracker.maxCostUsd = nextLimit;
    } else if (approvalType === "step_limit") {
      this.maxSteps = Math.trunc(nextLimit);
    } else if (approvalType === "runtime_limit") {
      this.maxRuntimeSec = Math.trunc(nextLimit);
    }
  }
}
