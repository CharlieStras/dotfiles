return {
  {
    "nvim-treesitter/nvim-treesitter",
    lazy = false,
    -- The updater waits for parsers in the new Neovim process before switching.
    build = not vim.env.NVIM_MAINTENANCE and ":TSUpdate" or nil,
    config = function()
      require("nvim-treesitter").setup({
        install_dir = vim.fn.stdpath("data") .. "/site",
      })
      local languages = {
        "lua",
        "java",
        "scala",
        "javascript",
        "typescript",
        "tsx",
        "markdown",
        "markdown_inline",
      }
      if not vim.env.NVIM_MAINTENANCE then
        require("nvim-treesitter").install(languages)
      elseif vim.env.NVIM_MAINTENANCE == "verify" then
        assert(require("nvim-treesitter").install(languages):wait(180000), "Parser installation failed")
      end
      vim.diagnostic.config({
        virtual_text = true,
        signs = true,
        underline = true,
        update_in_insert = false,
        severity_sort = true,
        float = {
          border = "rounded",
          source = true,
        },
      })
      vim.api.nvim_create_autocmd("FileType", {
        pattern = {
          "lua",
          "java",
          "scala",
          "javascript",
          "javascriptreact",
          "typescript",
          "typescriptreact",
          "markdown",
          "markdown_inline",
        },
        callback = function()
          -- syntax highlighting, provided by Neovim
          vim.treesitter.start()
          -- folds, provided by Neovim
          vim.wo[0][0].foldexpr = "v:lua.vim.treesitter.foldexpr()"
          vim.wo[0][0].foldmethod = "expr"
          vim.wo.foldlevel = 99
          -- indentation, provided by nvim-treesitter
          vim.bo.indentexpr = "v:lua.require'nvim-treesitter'.indentexpr()"
        end,
      })
    end,
  },
}
