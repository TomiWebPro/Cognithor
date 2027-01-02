# Third-party notices

This project includes or adapts the following third-party works.

## OpenCode (`anomalyco/opencode`)

- Source: https://github.com/anomalyco/opencode
- License: MIT
- Used for: provider catalog routing knowledge in `endpoint/provider_sync.py`
  (`CATALOG_ROUTES` base URLs and protocol mappings, adapted from
  `packages/ai/script/catalog.ts`). The runtime models.dev catalog format and
  provider metadata model were also studied from OpenCode.

```
MIT License

Copyright (c) 2025 opencode

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## models.dev

- Source: https://models.dev (`https://models.dev/api.json`)
- Used at runtime as the public provider/model/pricing catalog. No models.dev
  code is bundled.

## agent-browser

- Source: https://github.com/vercel-labs/agent-browser
- License: Apache-2.0
- Used at runtime by the `browser` app, when the user has installed it. It is run as a
  separate program; none of its code is bundled.
