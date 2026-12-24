-- Bootstrap lazy.nvim
local lazypath = vim.fn.stdpath("data") .. "/lazy/lazy.nvim"
if not (vim.uv or vim.loop).fs_stat(lazypath) then
  local lazyrepo = "https://github.com/folke/lazy.nvim.git"
  local lockfile = vim.fn.stdpath("config") .. "/lazy-lock.json"
  local out = vim.fn.system({ "git", "clone", "--filter=blob:none", "--branch=stable", lazyrepo, lazypath })
  if vim.v.shell_error == 0 and vim.fn.filereadable(lockfile) == 1 then
    local lock = vim.json.decode(table.concat(vim.fn.readfile(lockfile), "\n"))
    if lock["lazy.nvim"] then
      out = vim.fn.system({ "git", "-C", lazypath, "checkout", "--detach", lock["lazy.nvim"].commit })
    end
  end
  if vim.v.shell_error ~= 0 then
    if vim.env.NVIM_MAINTENANCE then
      error(out)
    end
    vim.api.nvim_echo({
      { "Failed to clone lazy.nvim:\n", "ErrorMsg" },
      { out, "WarningMsg" },
      { "\nPress any key to exit..." },
    }, true, {})
    vim.fn.getchar()
    os.exit(1)
  end
end
vim.opt.rtp:prepend(lazypath)

-- Make sure to setup `mapleader` and `maplocalleader` before
-- loading lazy.nvim so that mappings are correct.
-- This is also a good place to setup other settings (vim.opt)
vim.g.mapleader = " "
vim.g.maplocalleader = "\\"

-- Setup lazy.nvim
require("lazy").setup({
  spec = {
    { "folke/tokyonight.nvim", lazy = false, priority = 1000, opts = {}, config = function() vim.cmd.colorscheme "tokyonight" end },
    -- import your plugins
    { import = "plugins" },
  },
  install = { missing = vim.env.NVIM_MAINTENANCE ~= "check" },
  checker = { enabled = vim.env.NVIM_MAINTENANCE == nil, frequency = 86400, notify = true },
  headless = vim.env.NVIM_MAINTENANCE and { process = false, task = false, log = false, colors = false } or nil,
})

-- Let lazy.nvim check plugins. Check the editor separately without blocking startup.
vim.api.nvim_create_autocmd("UIEnter", {
  once = true,
  callback = function()
    local manager = vim.fn.expand("~/.local/bin/nvim-check")
    if vim.fn.executable(manager) == 1 then
      vim.system({ manager, "--daily" }, { text = true }, vim.schedule_wrap(function(result)
        if result.code == 0 and result.stdout and result.stdout ~= "" then
          vim.notify(vim.trim(result.stdout))
        end
      end))
    end
  end,
})
