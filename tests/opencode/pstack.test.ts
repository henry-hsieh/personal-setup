import { expect, test } from "bun:test"
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { pathToFileURL } from "node:url"
import { spawnSync } from "node:child_process"

const home = process.env.HOME!
const root = path.join(home, ".local/share/personal-setup/pstack")
const cache = path.join(home, ".cache/pstack")
const configPath = path.join(home, ".config/opencode/opencode.jsonc")
const pluginPath = path.join(root, "opencode/index.js")

test("packaged pstack registers skills, subagents and root-only routing", async () => {
  const plugin = (await import(pathToFileURL(pluginPath).href)).default
  const skills = new Map<string, any>()
  const agents = new Map<string, any>()
  let contextHook: any
  let parentID: string | undefined
  const temporaryConfig = mkdtempSync(path.join(tmpdir(), "pstack-config-"))
  const originalConfig = process.env.XDG_CONFIG_HOME
  process.env.XDG_CONFIG_HOME = temporaryConfig
  const sheet = path.join(temporaryConfig, "opencode/pstack-models.md")
  mkdirSync(path.dirname(sheet), { recursive: true })
  try {
    await plugin.setup({
      skill: {
        transform: (edit: any) => edit({
          get: (id: string) => skills.get(id),
          add: (skill: any) => skills.set(skill.id, skill),
        }),
        list: () => ({ data: [...skills.values()] }),
      },
      session: {
        get: () => ({ parentID }),
        hook: (name: string, hook: any) => {
          expect(name).toBe("context")
          contextHook = hook
        },
      },
      agent: {
        transform: (edit: any) => edit({
          get: (id: string) => agents.get(id),
          update: (id: string, update: any) => {
            const entry = { permissions: [] }
            update(entry)
            agents.set(id, entry)
          },
        }),
      },
    })
    for (const id of ["poteto-mode", "swarm", "setup-pstack", "statechart"]) {
      expect(existsSync(skills.get("pstack-" + id).path)).toBe(true)
    }
    expect(agents.get("pstack:poteto-agent").mode).toBe("subagent")
    expect(agents.get("pstack:poteto-agent").permissions).toContainEqual({
      action: "question", resource: "*", effect: "deny",
    })

    const event = () => ({ sessionID: "test-session", system: [] as { text: string }[] })
    const rootEvent = event()
    await contextHook(rootEvent)
    expect(rootEvent.system[0].text).toContain("pstack-poteto-mode")
    parentID = "parent"
    const childEvent = event()
    await contextHook(childEvent)
    expect(childEvent.system).toHaveLength(0)
    parentID = undefined
    writeFileSync(sheet, "session hook: off\n")
    const disabledEvent = event()
    await contextHook(disabledEvent)
    expect(disabledEvent.system).toHaveLength(0)
  } finally {
    if (originalConfig === undefined) delete process.env.XDG_CONFIG_HOME
    else process.env.XDG_CONFIG_HOME = originalConfig
    rmSync(temporaryConfig, { recursive: true, force: true })
  }
})

test("local plugin loads in OpenCode V2 with a relocated home", () => {
  const relocated = mkdtempSync(path.join(tmpdir(), "pstack-relocate-"))
  try {
    const config = JSON.parse(readFileSync(configPath, "utf8"))
    const pstack = config.plugins.find((entry: any) => entry.package?.endsWith("/pstack/opencode"))
    expect(pstack).toBeDefined()
    expect(config.instructions).toContain("~/.config/opencode/pstack-models.md")
    const configDir = path.join(relocated, ".config/opencode")
    mkdirSync(configDir, { recursive: true })
    cpSync(root, path.join(relocated, ".local/share/personal-setup/pstack"), { recursive: true })
    writeFileSync(path.join(configDir, "opencode.jsonc"), JSON.stringify({
      update: "disable", plugins: [pstack], instructions: config.instructions,
    }))
    const result = spawnSync(path.join(home, ".local/bin/opencode"), ["debug", "agents", "--standalone"], {
      cwd: relocated,
      env: {
        ...process.env, HOME: relocated, XDG_CONFIG_HOME: path.join(relocated, ".config"),
        XDG_CACHE_HOME: path.join(relocated, ".cache"), XDG_DATA_HOME: path.join(relocated, ".local/share"),
        XDG_STATE_HOME: path.join(relocated, ".local/state"), OPENCODE_CONFIG_DIR: configDir,
        OPENCODE_CONFIG: "", HTTP_PROXY: "http://127.0.0.1:9", HTTPS_PROXY: "http://127.0.0.1:9",
      },
      encoding: "utf8",
      timeout: 30_000,
    })
    expect(result.stderr).not.toContain("Failed to load plugin")
    expect(result.status).toBe(0)
    expect(JSON.parse(result.stdout)).toContainEqual(expect.objectContaining({
      id: "pstack:poteto-agent", mode: "subagent",
    }))
  } finally {
    rmSync(relocated, { recursive: true, force: true })
  }
}, 40_000)

test("Commander cache is usable after relocation without registry access", () => {
  const relocated = mkdtempSync(path.join(tmpdir(), "pstack-cache-"))
  try {
    const relocatedCache = path.join(relocated, ".cache")
    cpSync(cache, path.join(relocatedCache, "pstack"), { recursive: true })
    const result = spawnSync(process.execPath, ["-e", `
      import { ensureDependenciesInstalled, loadCommander } from "./bootstrap.ts";
      ensureDependenciesInstalled();
      const { Command } = await loadCommander();
      console.log(new Command().name("offline").name());
    `], {
      cwd: path.join(root, "skills/poteto-mode/scripts"),
      env: {
        ...process.env, HOME: relocated, XDG_CACHE_HOME: relocatedCache,
        BUN_INSTALL_CACHE_DIR: path.join(relocated, "empty-bun-cache"),
        npm_config_registry: "http://127.0.0.1:9", HTTP_PROXY: "http://127.0.0.1:9",
        HTTPS_PROXY: "http://127.0.0.1:9",
      },
      encoding: "utf8",
      timeout: 15_000,
    })
    expect(result.status).toBe(0)
    expect(result.stdout.trim()).toBe("offline")
    expect(result.stderr).toBe("")
  } finally {
    rmSync(relocated, { recursive: true, force: true })
  }
}, 20_000)

test("statechart uses the bundled TLC pin rather than mise", () => {
  const work = mkdtempSync(path.join(tmpdir(), "pstack-statechart-"))
  try {
    const source = path.join(work, "Smoke.tla")
    writeFileSync(source, `---- MODULE Smoke ----
EXTENDS Naturals
VARIABLE x
Init == x = 0
Next == x' = (x + 1) % 2
Safe == x \\in 0..1
====
`)
    writeFileSync(path.join(work, "Smoke.cfg"), "INIT Init\nNEXT Next\nINVARIANT Safe\n")
    const result = spawnSync(process.execPath, [
      path.join(root, "skills/statechart/scripts/statechart.ts"), source,
    ], {
      cwd: work,
      env: { ...process.env, TLA2TOOLS: path.join(home, ".local/share/tlaplus/tla2tools.jar") },
      encoding: "utf8",
      timeout: 45_000,
    })
    if (result.status !== 0) console.error(result.stdout, result.stderr)
    expect(result.status).toBe(0)
    expect(existsSync(path.join(work, "Smoke-chart"))).toBe(true)
  } finally {
    rmSync(work, { recursive: true, force: true })
  }
}, 50_000)
