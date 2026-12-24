-- Run in a headless process. lazy.nvim reports task failures separately from
-- Neovim's exit code, so make them visible to the installer.
local function run()
  local action = vim.env.NVIM_MAINTENANCE
  local checker = require("lazy.manage.checker")
  assert(vim.v.errmsg == "", vim.v.errmsg)
  assert(not checker.has_errors(), "Plugin installation failed")
  if action == "verify" and vim.env.NVIM_UPDATE_PARSERS == "1" then
    assert(require("nvim-treesitter").update():wait(180000), "Tree-sitter parser update failed")
  end
  -- blink.cmp's optional build hook can return successfully after a failed
  -- cargo invocation. Preserve an existing native matcher across upgrades.
  if action == "verify" and vim.env.NVIM_REQUIRE_BLINK == "1" then
    assert(require("blink.cmp").library_available(), "blink.cmp native build failed")
    require("blink.cmp.fuzzy.rust")
  end
  if action == "update" or action == "check" then
    require("lazy")[action]({ wait = true, show = false, concurrency = 4 })
    if checker.has_errors() then
      local failed = {}
      for _, plugin in ipairs(require("lazy").plugins()) do
        if require("lazy.core.plugin").has_errors(plugin) then
          table.insert(failed, plugin.name)
        end
      end
      error("Plugin tasks failed: " .. table.concat(failed, ", ") .. ". See :Lazy for details.")
    end
    if action == "check" then
      checker.fast_check({ report = false })
      local names = vim.deepcopy(checker.updated)
      table.sort(names)
      io.write(#names == 0 and "Plugins are current.\n" or "Plugin updates: " .. table.concat(names, ", ") .. "\n")
    end
  end
  assert(vim.v.errmsg == "", vim.v.errmsg)
end

local ok, err = pcall(run)
if not ok then
  vim.api.nvim_err_writeln(tostring(err))
  vim.cmd("cquit 1")
end
vim.cmd("qa!")
