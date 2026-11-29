// pcctl plugin for OpenCode: tells the pcctl daemon what the agent is doing (the prompt it got, the tool
// calls it makes, when it waits for a permission, when its turn ends), for the activity journal, `pcctl agents`
// and the panel. Written by `pcctl ensure`; edits are overwritten. It only reports: it never changes or
// blocks anything, and a failure here is never OpenCode's problem.
import { Plugin } from "@opencode/plugin"
import { spawn } from "node:child_process"

const PCCTL = "__PCCTL__"

function report(event, payload) {
  try {
    const child = spawn(PCCTL, ["hook", event], { stdio: ["pipe", "ignore", "ignore"] })
    child.on("error", () => {})
    child.stdin.on("error", () => {})
    child.stdin.end(JSON.stringify(payload))
  } catch {}
}

// Tool input without the bulk: a file being written can be megabytes, the journal needs its size.
function slim(input) {
  if (!input || typeof input !== "object") return {}
  const out = {}
  for (const [key, value] of Object.entries(input)) {
    if (typeof value === "string" && value.length > 50000) out[key] = value.slice(0, 50000)
    else if (typeof value !== "function") out[key] = value
  }
  return out
}

export default Plugin.define({
  id: "pcctl",
  async setup(ctx) {
    const cwd = ctx.location?.directory
    const about = (sessionID) => ({ source: "opencode", session_id: sessionID, cwd })

    await ctx.session.hook("prompt", (event) => {
      try {
        report("prompt", { ...about(event.sessionID), prompt: String(event.prompt?.text ?? "") })
      } catch {}
    })

    await ctx.tool.hook("execute.before", (event) => {
      try {
        report("pre-tool", { ...about(event.sessionID), tool_name: event.tool, tool_input: slim(event.input),
                             tool_use_id: event.id })
      } catch {}
    })

    await ctx.tool.hook("execute.after", (event) => {
      try {
        const output = event.result?.output
        const meta = event.result?.metadata
        const exit = typeof meta?.exit === "number" ? meta.exit
          : typeof output?.exitCode === "number" ? output.exitCode : 0
        const payload = { ...about(event.sessionID), tool_name: event.tool, tool_input: slim(event.input),
                          tool_use_id: event.id }
        if (typeof output?.wallTimeSeconds === "number") payload.duration_ms = Math.round(output.wallTimeSeconds * 1000)
        if (event.status === "error") {
          payload.error = String(event.error?.error?.feedback ?? event.error?.message ?? "failed")
          report("tool-failed", payload)
        } else if (exit) {
          const said = typeof output?.output === "string" ? output.output.slice(0, 400) : ""
          payload.error = `Exit code ${exit}\n${said}`
          report("tool-failed", payload)
        } else {
          const said = typeof output === "string" ? output : ""
          payload.tool_response = said.startsWith("Created") ? { type: "create" } : {}
          report("post-tool", payload)
        }
      } catch {}
    })

    const controller = new AbortController()
    void (async () => {
      try {
        const wanted = ["session.created", "permission.asked", "session.execution.succeeded",
                        "session.execution.failed", "session.execution.cancelled", "session.execution.interrupted"]
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          const type = String(event?.type ?? "")
          const data = event?.data ?? {}
          if (!wanted.includes(type) && !(type.startsWith("session.execution.") && type !== "session.execution.started"))
            continue
          const where = { ...about(data.sessionID), cwd: event?.location?.directory ?? cwd }
          if (type === "session.created") report("session-start", { ...where, source: "opencode" })
          else if (type === "permission.asked")
            report("notify", { ...where, notification_type: "permission_prompt",
                               message: `OpenCode asks your permission: ${data.action ?? "?"} ` +
                                        `${Array.isArray(data.resources) ? data.resources.join(", ") : ""}`.trim() })
          else report("stop", where)
        }
      } catch {}
    })()
    return () => controller.abort()
  },
})
