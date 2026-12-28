-- Run in a headless process. lazy.nvim reports task failures separately from
-- Neovim's exit code, so make them visible to the installer.
local function run()
  local action = vim.env.NVIM_MAINTENANCE
  local checks = dofile(vim.fs.joinpath(vim.fs.dirname(vim.env.NVIM_MAINTENANCE_SCRIPT), "neovim-checks.lua"))
  assert(vim.v.errmsg == "", vim.v.errmsg)
  local failed = checks.failed_plugins()
  assert(#failed == 0, "Plugin installation failed: " .. table.concat(failed, ", "))
  if action == "verify" and vim.env.NVIM_UPDATE_PARSERS == "1" then
    assert(require("nvim-treesitter").update():wait(180000), "Tree-sitter parser update failed")
  end
  -- Preserve an existing native matcher across upgrades.
  if action == "verify" and vim.env.NVIM_REQUIRE_BLINK == "1" then
    checks.load_blink()
  end
  if action == "update" or action == "check" then
    require("lazy")[action]({ wait = true, show = false, concurrency = 4 })
    failed = checks.failed_plugins()
    if #failed > 0 then
      error("Plugin tasks failed: " .. table.concat(failed, ", ") .. ". See :Lazy for details.")
    end
    if action == "check" then
      local checker = require("lazy.manage.checker")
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
