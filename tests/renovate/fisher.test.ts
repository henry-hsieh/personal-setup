import { expect, test } from "bun:test"

const root = new URL("../../", import.meta.url)
const pluginsPath = "src/settings/.config/fish/fish_plugins"
const plugins = await Bun.file(new URL(pluginsPath, root)).text()
const bootstrap = Bun.YAML.parse(await Bun.file(new URL("packages/fisher/package.yaml", root)).text()) as {
  name: string
  package: string
  datasource: string
  version: string
}

type RegexManager = {
  customType: string
  managerFilePatterns: string[]
  matchStrings: string[]
  depNameTemplate?: string
  packageNameTemplate?: string
  datasourceTemplate?: string
  versioningTemplate?: string
}

type PackageRule = {
  groupName?: string
  extractVersion?: string
}

const config = Bun.JSON5.parse(await Bun.file(new URL(".github/renovate.json5", root)).text()) as {
  enabledManagers: string[]
  customManagers: RegexManager[]
  packageRules: PackageRule[]
}

const fisherManagers = config.customManagers.filter((manager) => manager.packageNameTemplate === bootstrap.package)
const fisherRules = config.packageRules.filter((rule) => rule.groupName === "Fisher")

function extractedTags(contents: string): (string | undefined)[] {
  return fisherManagers.flatMap((manager) =>
    manager.matchStrings.flatMap((pattern) =>
      Array.from(contents.matchAll(new RegExp(pattern, "g")), (match) => match.groups?.currentValue),
    ),
  )
}

test("Fisher self-installs exactly once from the bootstrapped tag", () => {
  const entries = plugins.split(/\r?\n/).filter((line) => line.split("@")[0] === bootstrap.package)
  expect(entries).toEqual([`${bootstrap.package}@${bootstrap.version}`])
  expect(extractedTags(plugins)).toEqual([bootstrap.version])
})

test("the Fisher regex manager scans only the shipped plugin list", () => {
  expect(config.enabledManagers).toContain("custom.regex")
  expect(fisherManagers).toHaveLength(1)
  expect(fisherManagers[0]?.customType).toBe("regex")
  const patterns = fisherManagers.flatMap((manager) =>
    manager.managerFilePatterns.map((pattern) => new RegExp(pattern.slice(1, -1))),
  )
  const scans = (path: string) => patterns.some((pattern) => pattern.test(path))

  expect(scans(pluginsPath)).toBe(true)
  expect(scans(`${pluginsPath}.bak`)).toBe(false)
  expect(scans(`backup/${pluginsPath}`)).toBe(false)
  expect(scans(pluginsPath.replace("/.config/", "/xconfig/"))).toBe(false)
})

test.each([
  ["at the beginning of a file", "jorgebucaran/fisher@5.1.0\nplttn/tide@v7\n", "5.1.0"],
  ["between CRLF lines", "plttn/tide@v7\r\njorgebucaran/fisher@v5.1.0\r\npatrickf1/fzf.fish", "v5.1.0"],
  ["at EOF without a newline", "plttn/tide@v7\njorgebucaran/fisher@5.1.0-rc.1", "5.1.0-rc.1"],
])("extracts the complete Fisher tag %s", (_description, contents, tag) => {
  expect(extractedTags(contents)).toEqual([tag])
})

test.each([
  ["an unpinned entry", "jorgebucaran/fisher"],
  ["an empty tag", "jorgebucaran/fisher@"],
  ["a commented entry", "# jorgebucaran/fisher@5.1.0"],
  ["a tag with a hash suffix", "jorgebucaran/fisher@5.1.0#comment"],
  ["a similarly named plugin", "jorgebucaran/fisher-tools@5.1.0"],
  ["another owner's repository", "other/jorgebucaran/fisher@5.1.0"],
])("ignores %s", (_description, entry) => {
  expect(extractedTags(`plttn/tide@v7\n${entry}\n`)).toEqual([])
})

test("the plugin list and package definition share the Fisher release group", () => {
  expect(fisherManagers).toEqual([
    expect.objectContaining({
      depNameTemplate: bootstrap.name,
      packageNameTemplate: bootstrap.package,
      datasourceTemplate: bootstrap.datasource,
      versioningTemplate: "semver",
    }),
  ])
  expect(fisherRules).toEqual([
    expect.objectContaining({
      matchManagers: ["custom.regex"],
      matchDatasources: [bootstrap.datasource],
      matchPackageNames: [bootstrap.package],
    }),
  ])
})

test.each(["5.1.0", "v5.1.0", "5.1.0-rc.1"])("the shared rule preserves the exact release tag %s", (tag) => {
  const pattern = fisherRules[0]?.extractVersion
  expect(pattern).toBeDefined()
  expect(new RegExp(pattern!).exec(tag)?.groups?.version).toBe(tag)
})
