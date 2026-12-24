return {
  {
    "saghen/blink.cmp",
    dependencies = {
      "saghen/blink.lib",
      -- optional: provides snippets for the snippet source
      "rafamadriz/friendly-snippets",
    },
    build = function()
      -- On macOS 27, dyld can reject blink's dylib linked with SDK 27.
      -- Use the compatible CLT SDK for this build only, respecting explicit overrides.
      local sdk = "/Library/Developer/CommandLineTools/SDKs/MacOSX26.sdk"
      local original = vim.env.SDKROOT
      if not original and vim.uv.os_uname().release:match("^27%.") and vim.fn.isdirectory(sdk) == 1 then
        vim.env.SDKROOT = sdk
      end
      local ok, err = pcall(function()
        require("blink.cmp").build():wait(300000)
      end)
      vim.env.SDKROOT = original
      if not ok then
        vim.notify(tostring(err), vim.log.levels.WARN)
      end
    end,

    enabled = function()
      return vim.g.vscode == nil
    end,

    ---@module 'blink.cmp'
    ---@type blink.cmp.Config
    opts = {
      -- 'default' (recommended) for mappings similar to built-in completions (C-y to accept)
      -- 'super-tab' for mappings similar to vscode (tab to accept)
      -- 'enter' for enter to accept
      -- 'none' for no mappings
      --
      -- All presets have the following mappings:
      -- C-space: Open menu or open docs if already open
      -- C-n/C-p or Up/Down: Select next/previous item
      -- C-e: Hide menu
      -- C-k: Toggle signature help (if signature.enabled = true)
      --
      -- See :h blink-cmp-config-keymap for defining your own keymap
      keymap = { preset = "default" },

      -- (Default) Only show the documentation popup when manually triggered
      completion = { documentation = { auto_show = false } },

      -- (Default) list of enabled providers defined so that you can extend it
      -- elsewhere in your config, without redefining it, due to `opts_extend`
      sources = { default = { "lsp", "path", "snippets", "buffer" } },

      -- (Default) Rust fuzzy matcher for typo resistance and significantly better performance
      -- You may use a lua implementation instead by using `implementation = "lua"`
      -- See the fuzzy documentation for more information
      -- Warn and fall back to Lua if the build failed (e.g. no cargo yet)
      fuzzy = { implementation = "prefer_rust_with_warning" },
    },
  },
}
