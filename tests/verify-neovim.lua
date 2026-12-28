-- Loaded by scripts/test-neovim.py with `nvim --cmd`, before the user's
-- configuration. It only listens until startup ends, so plugins load as usual.
-- Then it writes facts and probe results to $NVIM_TEST_REPORT. The Python side
-- decides what passes: Neovim exits with 0 after most startup errors.
local mode = vim.env.NVIM_TEST_MODE
local languages_timeout = tonumber(vim.env.NVIM_TEST_PARSER_TIMEOUT or 900) * 1000
local LSP_TIMEOUT = 90000
local FORMAT_TIMEOUT = 30000

local report = { mode = mode, step = "startup", complete = false, notifications = {}, checks = {} }

local function save()
  local path = vim.env.NVIM_TEST_REPORT
  local file = assert(io.open(path .. ".tmp", "w"))
  file:write(vim.json.encode(report))
  file:close()
  assert(vim.uv.fs_rename(path .. ".tmp", path))
end

-- A timeout can then name the step that was running.
local function step(name)
  report.step = name
  save()
end

local function check(group, name, fn)
  step(group .. ": " .. name)
  local ok, result = xpcall(fn, function(err)
    -- Keep the position in other files, but not in this one
    return type(err) == "string" and (err:gsub("^%S*verify%-neovim%.lua:%d+: ", "")) or vim.inspect(err)
  end)
  table.insert(report.checks, { group = group, name = name, ok = ok, detail = result and tostring(result) or "" })
end

local notify = vim.notify
vim.notify = function(msg, level, opts)
  if (level or 0) >= vim.log.levels.WARN then
    table.insert(report.notifications, { level = level, message = tostring(msg) })
  end
  return notify(msg, level, opts)
end

-- ── Facts ────────────────────────────────────────────────────────────────────

local function messages()
  return vim.api.nvim_exec2("messages", { output = true }).output
end

local function plugin_facts()
  local config = require("lazy.core.config")
  local list = {}
  for name, plugin in pairs(config.plugins) do
    local tasks = {}
    for _, task in ipairs(plugin._.tasks or {}) do
      table.insert(tasks, {
        name = task.name,
        failed = task:has_errors(),
        output = task:has_errors() and task:output(vim.log.levels.ERROR) or nil,
      })
    end
    local build = plugin.build
    if build == nil and (vim.uv.fs_stat(plugin.dir .. "/build.lua") or vim.uv.fs_stat(plugin.dir .. "/build/init.lua")) then
      build = true
    end
    table.insert(list, {
      name = name,
      dir = plugin.dir,
      installed = plugin._.installed == true,
      loaded = plugin._.loaded ~= nil,
      is_local = plugin._.is_local == true,
      build = build ~= nil and build ~= false,
      tasks = tasks,
    })
  end
  local disabled = vim.tbl_keys(vim.tbl_extend("keep", config.spec.disabled, config.spec.ignore_installed))
  table.sort(disabled)
  report.plugins = list
  report.disabled = disabled
end

local function parser_state(lang, log)
  local site = vim.fn.stdpath("data") .. "/site/"
  local complete = vim.uv.fs_stat(site .. "parser/" .. lang .. ".so")
    and vim.uv.fs_stat(site .. "parser-info/" .. lang .. ".revision")
    and vim.uv.fs_stat(site .. "queries/" .. lang)
  if complete then
    return "installed"
  end
  local failure = log:match("%[nvim%-treesitter/install/" .. vim.pesc(lang) .. "%] error: ([^\n]*)")
  return failure and "failed" or "pending", failure
end

-- The configuration starts these installs without waiting for them. Wait for a
-- final state of each parser. A second install() call would hide a failed download.
local function wait_for_parsers()
  report.parsers = {}
  vim.wait(languages_timeout, function()
    local pending, log = false, messages()
    for _, lang in ipairs(require("config.parsers")) do
      local state, err = parser_state(lang, log)
      report.parsers[lang] = { state = state, error = err }
      pending = pending or state == "pending"
    end
    return not pending
  end, 200)
end

-- ── Native modules ───────────────────────────────────────────────────────────

-- One functional check for each plugin with a build step. test-neovim.py fails if
-- a plugin with a build step is missing here.
local native = {
  ["blink.cmp"] = function()
    dofile(vim.env.NVIM_TEST_CHECKS).load_blink()
    local fuzzy = require("blink.cmp.fuzzy")
    assert(
      fuzzy.implementation_type == "rust",
      "blink.cmp fell back to its " .. fuzzy.implementation_type .. " fuzzy matcher"
    )
    vim.cmd.enew()
    local items = {}
    for _, label in ipairs({ "unrelated", "vim_notify", "nvim_buf_get_name" }) do
      table.insert(items, { label = label, kind = 3, score_offset = 0, source_id = "test" })
    end
    -- "bufname" has gaps in the label, so a plain substring search cannot match
    local found = fuzzy.fuzzy("bufname", 7, { test = items }, "prefix")
    assert(#found == 1 and found[1].label == "nvim_buf_get_name", "Wrong matches: " .. vim.inspect(found))
    local _, path = fuzzy.get_lib()
    return path
  end,
  ["telescope-fzf-native.nvim"] = function()
    require("telescope").load_extension("fzf")
    assert(require("telescope").extensions.fzf.native_fzf_sorter(), "The fzf extension has no sorter")
    local fzf = require("fzf_lib")
    local slab, pattern = fzf.allocate_slab(), fzf.parse_pattern("fbr", 0)
    local match, miss = fzf.get_score("foo_bar", pattern, slab), fzf.get_score("unrelated", pattern, slab)
    fzf.free_pattern(pattern)
    fzf.free_slab(slab)
    assert(match > 0 and miss == 0, ("Wrong scores: %s and %s"):format(match, miss))
    return ("score %d"):format(match)
  end,
  ["nvim-treesitter"] = function()
    return "parsers are checked one by one"
  end,
}

-- ── Tree-sitter ──────────────────────────────────────────────────────────────

local samples = {
  lua = { "sample.lua", 'local greeting = "hello"\nprint(greeting)\n' },
  java = { "Sample.java", "class Sample {\n  int twice(int x) {\n    return x * 2;\n  }\n}\n" },
  scala = { "Sample.scala", "object Sample {\n  def twice(x: Int): Int = x * 2\n}\n" },
  javascript = { "sample.js", "const twice = (x) => x * 2;\n" },
  typescript = { "sample.ts", "const twice = (x: number): number => x * 2;\n" },
  tsx = { "sample.tsx", 'const view = (name: string) => <p className="a">{name}</p>;\n' },
  markdown = { "sample.md", "# Title\n\nSome *text* and `code`.\n\n```lua\nprint(1)\n```\n" },
  -- Has no file type of its own. Markdown injects it.
  markdown_inline = { nil, "Some *text*, `code` and a [link](https://example.com)." },
}

local function check_parser(lang)
  local sample = assert(samples[lang], "No code sample for this language in tests/verify-neovim.lua")
  local site = vim.fs.normalize(vim.fn.stdpath("data") .. "/site/parser/" .. lang .. ".so")
  local files = vim.api.nvim_get_runtime_file("parser/" .. lang .. ".so", true)
  assert(files[1] and vim.fs.normalize(files[1]) == site, "Neovim would load " .. tostring(files[1]) .. ", not " .. site)
  assert(vim.treesitter.language.add(lang))

  local info = require("nvim-treesitter.parsers")[lang].install_info
  local file = assert(io.open(vim.fn.stdpath("data") .. "/site/parser-info/" .. lang .. ".revision"))
  local installed = vim.trim(file:read("*a"))
  file:close()
  assert(
    not info.revision or installed == info.revision,
    ("Parser revision: expected %s, installed %s"):format(info.revision, installed)
  )

  local text = sample[2]
  local root = assert(vim.treesitter.get_string_parser(text, lang):parse()[1]:root())
  assert(root:named_child_count() > 0 and not root:has_error(), "Invalid syntax tree: " .. root:sexpr())

  local queries = {}
  for _, name in ipairs({ "highlights", "injections", "folds", "indents", "locals" }) do
    if #vim.treesitter.query.get_files(lang, name) > 0 then
      assert(vim.treesitter.query.get(lang, name), "Could not load the query " .. name)
      table.insert(queries, name)
    end
  end
  local captures = 0
  for _ in assert(vim.treesitter.query.get(lang, "highlights"), "No highlights query"):iter_captures(root, text) do
    captures = captures + 1
  end
  assert(captures > 0, "The highlights query matches nothing in the sample")

  -- The real path: open a file and let the configuration start highlighting
  if sample[1] then
    local path = vim.fs.joinpath(vim.env.NVIM_TEST_PROJECT, "syntax", sample[1])
    vim.fn.writefile(vim.split(text, "\n", { trimempty = true }), path)
    vim.cmd.edit(path)
    assert(vim.treesitter.highlighter.active[vim.api.nvim_get_current_buf()], "No highlighting in " .. sample[1])
    vim.cmd.bwipeout({ bang = true })
  end
  return ("ABI %d, queries: %s%s"):format(
    vim.treesitter.language.inspect(lang).abi_version,
    table.concat(queries, " "),
    #files > 1 and "; overrides the parser bundled with Neovim" or ""
  )
end

-- ── Language servers ─────────────────────────────────────────────────────────

local function definition(line, column, expected)
  return function(client, buf)
    local params = {
      textDocument = vim.lsp.util.make_text_document_params(buf),
      position = { line = line, character = column },
    }
    local last
    -- A server can answer with nothing while it still loads the project
    local ok = vim.wait(LSP_TIMEOUT, function()
      last = client:request_sync("textDocument/definition", params, 5000, buf)
      local target = last and last.result and (last.result[1] or last.result)
      local range = target and (target.targetSelectionRange or target.range)
      return range and range.start.line == expected
    end, 200)
    assert(ok, "No correct definition from the server. Last answer: " .. vim.inspect(last))
    return "answers definition requests"
  end
end

-- One probe for each server enabled in the configuration
local servers = {
  lua_ls = { command = "lua-language-server", file = "lua/main.lua", probe = definition(1, 7, 0) },
  vtsls = { command = "vtsls", node = true, file = "web/main.ts", probe = definition(1, 13, 0) },
  eslint = {
    command = "vscode-eslint-language-server",
    node = true,
    file = "web/lint.js",
    probe = function(_, buf)
      local found
      local ok = vim.wait(LSP_TIMEOUT, function()
        found = vim.diagnostic.get(buf)
        return vim.iter(found):any(function(item)
          return item.code == "no-unused-vars"
        end)
      end, 200)
      assert(ok, "No no-unused-vars diagnostic. Diagnostics: " .. vim.inspect(found))
      return "reports no-unused-vars"
    end,
  },
}

local function check_command(name, node)
  local path = vim.fn.exepath(name)
  assert(path ~= "", name .. " is not on Neovim's PATH")
  local nvm = (vim.env.NVM_DIR or vim.env.HOME .. "/.nvm") .. "/versions/node/"
  assert(not node or vim.startswith(path, nvm), name .. " does not come from NVM: " .. path)
  return path
end

local function check_server(name)
  local server = assert(servers[name], "No probe for this language server in tests/verify-neovim.lua")
  local path = check_command(server.command, server.node)
  vim.cmd.edit(vim.fs.joinpath(vim.env.NVIM_TEST_PROJECT, server.file))
  local buf = vim.api.nvim_get_current_buf()
  local client
  vim.wait(LSP_TIMEOUT, function()
    client = vim.lsp.get_clients({ bufnr = buf, name = name })[1]
    return client and client.initialized
  end, 100)
  assert(client and client.initialized, "The server did not start, finish initialization and attach")
  local result = server.probe(client, buf)
  return ("%s; %s"):format(path, result)
end

-- ── Formatters ───────────────────────────────────────────────────────────────

local js = { "const  a = {b:1}", "const a = { b: 1 };" }
local json = { '{"a":1,"b":[1,2]}', '{ "a": 1, "b": [1, 2] }' }
-- File type → file name, unformatted text, expected text
local formats = {
  lua = { "format.lua", "local   a={1,2}", "local a = { 1, 2 }" },
  javascript = { "format.js", js[1], js[2] },
  javascriptreact = { "format.jsx", js[1], js[2] },
  typescript = { "format.ts", js[1], js[2] },
  typescriptreact = { "format.tsx", js[1], js[2] },
  json = { "format.json", json[1], json[2] },
  jsonc = { "format.jsonc", json[1], json[2] },
}

local function edit_sample(ft)
  local sample = assert(formats[ft], "No sample for this file type in tests/verify-neovim.lua")
  vim.cmd.edit(vim.fs.joinpath(vim.env.NVIM_TEST_PROJECT, "format", sample[1]))
  local buf = vim.api.nvim_get_current_buf()
  vim.bo[buf].filetype = ft
  vim.api.nvim_buf_set_lines(buf, 0, -1, false, { sample[2] })
  return buf, sample
end

-- Name the formatter. Otherwise stop_after_first never runs prettier, and an LSP
-- server can format the text instead.
local function check_formatter(formatter, filetypes)
  local info
  for _, ft in ipairs(filetypes) do
    local buf, sample = edit_sample(ft)
    info = require("conform").get_formatter_info(formatter, buf)
    assert(info.available, ("%s is not available: %s"):format(formatter, info.available_msg))
    local err
    require("conform").format({
      bufnr = buf,
      formatters = { formatter },
      lsp_format = "never",
      timeout_ms = FORMAT_TIMEOUT,
      quiet = true,
    }, function(e)
      err = e
    end)
    local text = table.concat(vim.api.nvim_buf_get_lines(buf, 0, -1, false), "\n")
    vim.cmd.bwipeout({ bang = true })
    assert(not err, ("%s: %s"):format(ft, tostring(err)))
    assert(text == sample[3], ("%s: expected %q, got %q"):format(ft, sample[3], text))
  end
  return ("%s; %s"):format(info.command, table.concat(filetypes, " "))
end

local function check_format_on_save(ft)
  local buf, sample = edit_sample(ft)
  vim.cmd.write({ bang = true })
  local text = table.concat(vim.fn.readfile(vim.api.nvim_buf_get_name(buf)), "\n")
  vim.cmd.bwipeout({ bang = true })
  assert(text == sample[3], ("Expected %q, saved %q"):format(sample[3], text))
end

-- ── Modes ────────────────────────────────────────────────────────────────────

local function check_features()
  for _, plugin in ipairs(report.plugins) do
    if plugin.build then
      check("native", plugin.name, function()
        return assert(native[plugin.name], "No check for this plugin's build step in tests/verify-neovim.lua")()
      end)
    end
  end
  for _, lang in ipairs(require("config.parsers")) do
    check("parser", lang, function()
      return check_parser(lang)
    end)
  end

  for _, config in ipairs(vim.lsp.get_configs({ enabled = true })) do
    check("server", config.name, function()
      return check_server(config.name)
    end)
  end
  report.lsp_log = vim.lsp.log.get_filename()

  local filetypes = {}
  for ft, names in vim.spairs(require("conform").formatters_by_ft) do
    for _, name in ipairs(names) do
      filetypes[name] = filetypes[name] or {}
      table.insert(filetypes[name], ft)
    end
  end
  for name, list in vim.spairs(filetypes) do
    check("formatter", name, function()
      return check_formatter(name, list)
    end)
  end
  for ft in vim.spairs(require("conform").formatters_by_ft) do
    check("save", ft, function()
      return check_format_on_save(ft)
    end)
  end

  -- In the Brewfile, but without a language server configuration in Neovim
  check("binary", "jdtls", function()
    return check_command("jdtls") .. (vim.lsp.is_enabled("jdtls") and "" or "; not enabled in Neovim")
  end)
end

-- The driver uses this mode for the first start with a UI, so the check is due.
local lazy_checked = false
local function wait_for_checker()
  if require("lazy.core.config").options.checker.enabled then
    local finished = vim.wait(300000, function()
      return lazy_checked
    end, 100)
    report.checker = { finished = finished, failed = dofile(vim.env.NVIM_TEST_CHECKS).failed_plugins() }
  end
end

local function run()
  report.ready_at = { vim.uv.gettimeofday() }
  report.config = vim.uv.fs_realpath(vim.fn.stdpath("config"))
  report.nvim = vim.uv.fs_realpath(vim.v.progpath)
  report.maintenance = vim.env.NVIM_MAINTENANCE ~= nil
  -- Without lazy.nvim there is nothing else to inspect
  if package.loaded["lazy.core.config"] and require("lazy.core.config").spec then
    if mode == "install" then
      step("parser installation")
      wait_for_parsers()
    elseif mode == "ui" then
      step("update checks")
      wait_for_checker()
    end
    step("plugin state")
    plugin_facts()
    report.failed_tasks = dofile(vim.env.NVIM_TEST_CHECKS).failed_plugins()
    if mode == "features" then
      check_features()
    end
  end
end

local function finish()
  local ok, err = xpcall(run, debug.traceback)
  if not ok then
    report.script_error = err
  end
  report.errmsg = vim.v.errmsg
  report.messages = messages()
  report.complete = ok
  report.step = ok and "exit" or report.step
  save()
  vim.cmd("qall!") -- a failed check can leave a modified buffer
end

if mode == "ui" then
  vim.api.nvim_create_autocmd("User", {
    pattern = "LazyCheck",
    callback = function()
      lazy_checked = true
    end,
  })
end

-- Leave the autocommand first: nested events such as FileType do not fire inside it.
-- lazy.nvim reports startup errors with vim.schedule(), so queue behind them.
vim.api.nvim_create_autocmd(mode == "ui" and "User" or "VimEnter", {
  pattern = mode == "ui" and "VeryLazy" or nil,
  once = true,
  callback = function()
    vim.schedule(function()
      vim.schedule(finish)
    end)
  end,
})
save()
