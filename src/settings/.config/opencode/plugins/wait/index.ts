import { Plugin } from "@opencode/plugin"
import type { ToolContext } from "@opencode/plugin/promise/tool"
import { WaitRpc } from "./rpc"

const WAIT_MODES = ["timeout", "user_message", "toast"] as const
const DEFAULT_SECONDS = 300
const MAX_SECONDS = 3600

type WaitMode = (typeof WAIT_MODES)[number]
type InboxReason = "user_message" | "session_notification"
type InboxEntry = InboxReason | "queued_notification"
type WaitReason = InboxReason | "toast" | "timeout" | "aborted" | "session_deleted" | "disposed"

interface WaitOptions {
  until?: string
  seconds?: number
}

interface WaitRequest {
  sessionID: string
  until: WaitMode
  settle: (reason: WaitReason) => void
}

interface InboxItem {
  type?: string
  delivery?: string
}

interface WaitEvent {
  type: string
  data?: {
    message?: string
    sessionID?: string
    inboxID?: string
    delivery?: string
    item?: InboxItem
  }
}

function inboxEntry(item?: InboxItem): InboxEntry | undefined {
  if (item?.type === "user") return "user_message"
  if (item?.type !== "synthetic") return
  // Follow OpenCode's delivery intent regardless of who created the notification.
  if (item.delivery === "steer") return "session_notification"
  if (item.delivery === "queue") return "queued_notification"
}

/** Track pending user messages and synthetic notifications independently for each session. */
export class WaitRuntime {
  private readonly requests = new Set<WaitRequest>()
  private readonly pending = new Map<string, Map<string, InboxEntry>>()
  private readonly closed = new Map<string, Set<string>>()
  private disposed = false

  private trackInboxEntry(sessionID: string, inboxID: string, entry: InboxEntry): void {
    if (this.closed.get(sessionID)?.has(inboxID)) return
    let entries = this.pending.get(sessionID)
    if (!entries) {
      entries = new Map()
      this.pending.set(sessionID, entries)
    }
    if (!entries.has(inboxID)) entries.set(inboxID, entry)
  }

  private forgetInboxEntry(sessionID: string, inboxID: string): void {
    const entries = this.pending.get(sessionID)
    entries?.delete(inboxID)
    if (entries?.size === 0) this.pending.delete(sessionID)
    let closed = this.closed.get(sessionID)
    if (!closed) {
      closed = new Set()
      this.closed.set(sessionID, closed)
    }
    closed.add(inboxID)
    if (closed.size > 1000) closed.delete(closed.values().next().value!)
  }

  private settleFromInbox(sessionID: string): void {
    const entries = this.pending.get(sessionID)
    if (!entries?.size) return
    const reasons = new Set(entries.values())
    let reason: InboxReason = "session_notification"
    if (reasons.has("user_message")) reason = "user_message"
    else if (!reasons.has("session_notification")) return

    const waiting = [...this.requests].filter((request) => request.sessionID === sessionID)
    if (waiting.length === 0) return
    if (reason === "session_notification") {
      // The host still delivers these notices. Remember their IDs so later waits don't wake on them again.
      for (const [inboxID, entry] of entries) {
        if (entry === "session_notification") this.forgetInboxEntry(sessionID, inboxID)
      }
    }
    for (const request of waiting) request.settle(reason)
  }

  processEvent(event: WaitEvent): void {
    if (this.disposed) return
    const sessionID = event.data?.sessionID
    const inboxID = event.data?.inboxID
    if (event.type === "session.inbox.enqueued" && sessionID && inboxID) {
      const entry = inboxEntry(event.data?.item)
      if (entry) {
        this.trackInboxEntry(sessionID, inboxID, entry)
        this.settleFromInbox(sessionID)
      }
    } else if (event.type === "session.inbox.delivery.changed" && sessionID && inboxID) {
      const entries = this.pending.get(sessionID)
      const entry = entries?.get(inboxID)
      if (entry === "queued_notification" && event.data?.delivery === "steer") {
        entries?.set(inboxID, "session_notification")
        this.settleFromInbox(sessionID)
      } else if (entry === "session_notification" && event.data?.delivery === "queue") {
        entries?.set(inboxID, "queued_notification")
      }
    } else if (
      (event.type === "session.inbox.delivered" || event.type === "session.inbox.cancelled") &&
      sessionID &&
      inboxID
    ) {
      this.forgetInboxEntry(sessionID, inboxID)
    } else if (event.type === "session.deleted" && sessionID) {
      this.pending.delete(sessionID)
      this.closed.delete(sessionID)
    }

    for (const request of this.requests) {
      if (event.type === "tui.toast.show" && request.until === "toast") {
        request.settle("toast")
      } else if (event.type === "session.deleted" && sessionID === request.sessionID) {
        request.settle("session_deleted")
      }
    }
  }

  /** Merge a TUI snapshot to recover inbox items that predate server startup. */
  syncPending(sessionID: string, inboxIDs: string[]): void {
    if (this.disposed) return
    for (const inboxID of inboxIDs) this.trackInboxEntry(sessionID, inboxID, "user_message")
    this.settleFromInbox(sessionID)
  }

  async wait(args: WaitOptions, context: Pick<ToolContext, "sessionID" | "signal">): Promise<string> {
    const until = args.until ?? "timeout"
    const seconds = args.seconds ?? DEFAULT_SECONDS
    if (!WAIT_MODES.includes(until as WaitMode)) return `Error: until must be one of: ${WAIT_MODES.join(", ")}`
    if (!Number.isFinite(seconds) || seconds <= 0) return "Error: seconds must be a positive finite number"
    if (seconds > MAX_SECONDS) return `Error: seconds must not exceed ${MAX_SECONDS}`
    if (this.disposed) return "Wait completed: plugin disposed"
    if (context.signal.aborted) return "Wait completed: interrupted"

    return new Promise<string>((resolve) => {
      let settled = false
      let timeout: ReturnType<typeof setTimeout> | undefined
      const request: WaitRequest = { sessionID: context.sessionID, until: until as WaitMode, settle }
      const abort = () => settle("aborted")

      function settle(reason: WaitReason): void {
        if (settled) return
        settled = true
        if (timeout !== undefined) clearTimeout(timeout)
        context.signal.removeEventListener("abort", abort)
        runtime.requests.delete(request)
        switch (reason) {
          case "user_message":
          case "session_notification":
          case "toast":
            resolve(`Wait completed: received ${reason} event`)
            break
          case "timeout":
            resolve(`Wait completed: timed out after ${seconds} seconds`)
            break
          case "aborted":
            resolve("Wait completed: interrupted")
            break
          case "session_deleted":
            resolve("Wait completed: session deleted")
            break
          case "disposed":
            resolve("Wait completed: plugin disposed")
            break
        }
      }

      const runtime = this
      this.requests.add(request)
      context.signal.addEventListener("abort", abort, { once: true })
      if (context.signal.aborted) {
        settle("aborted")
      } else {
        timeout = setTimeout(() => settle("timeout"), seconds * 1000)
        this.settleFromInbox(context.sessionID)
      }
    })
  }

  dispose(): void {
    this.disposed = true
    for (const request of [...this.requests]) request.settle("disposed")
    this.pending.clear()
    this.closed.clear()
  }
}

export default Plugin.define({
  id: "opencode-wait",
  async setup(ctx) {
    const runtime = new WaitRuntime()
    const controller = new AbortController()
    const rpc = await ctx.rpc.register(WaitRpc, {
      syncPending: async (input) => {
        const { sessionID, inboxIDs } = input as { sessionID: string; inboxIDs: string[] }
        runtime.syncPending(sessionID, inboxIDs)
        return {}
      },
    })
    const events = ctx.event.subscribe({
      signal: controller.signal,
      types: [
        "session.inbox.enqueued",
        "session.inbox.delivery.changed",
        "session.inbox.delivered",
        "session.inbox.cancelled",
        "session.deleted",
        "tui.toast.show",
      ],
    })
    void (async () => {
      try {
        for await (const event of events) runtime.processEvent(event)
      } catch (error) {
        if (!controller.signal.aborted) console.error("[opencode-wait] event subscription failed:", error)
        runtime.dispose()
      }
    })()

    await ctx.tool.transform((editor) => {
      editor.add({
        name: "wait",
        description:
          "Pause until a bounded timeout, a current-session user message, an immediate session notification, or a TUI toast. " +
          "Current-session user messages and synthetic notices sent with steer delivery interrupt every wait mode. " +
          "Use this instead of shell sleep commands when no other useful work is available.",
        input: {
          type: "object",
          properties: {
            until: { type: "string", enum: WAIT_MODES, default: "timeout" },
            seconds: { type: "number", exclusiveMinimum: 0, maximum: MAX_SECONDS, default: DEFAULT_SECONDS },
          },
          additionalProperties: false,
        },
        options: { codemode: false },
        execute: async (input, context) => ({ content: await runtime.wait(input as WaitOptions, context) }),
      })
    })
    return () => {
      controller.abort()
      runtime.dispose()
      void rpc.dispose()
    }
  },
})
