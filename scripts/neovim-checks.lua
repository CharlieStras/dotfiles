-- Checks inside Neovim, shared by neovim-plugins.lua (nvim-update) and
-- tests/verify-neovim.lua. Load with dofile().
local M = {}

-- Names of plugins with a failed lazy.nvim task. A headless Neovim records failed
-- processes only with `headless = { process = false }`, as in maintenance mode.
function M.failed_plugins()
  local failed = {}
  for _, plugin in ipairs(require("lazy").plugins()) do
    if require("lazy.core.plugin").has_errors(plugin) then
      table.insert(failed, plugin.name)
    end
  end
  table.sort(failed)
  return failed
end

-- Load blink.cmp's native matcher. blink.cmp itself falls back to Lua, and its
-- optional build hook can return successfully after a failed cargo invocation.
function M.load_blink()
  assert(require("blink.cmp").library_available(), "blink.cmp native build failed")
  return require("blink.cmp.fuzzy.rust")
end

return M
