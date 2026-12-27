# Living Evidence logo files

Made from the "菱形和嫩叶" mockup (Main.dc.html). The shapes and colors are copied unchanged. In the wordmark, the text has been converted to outlines, so it looks the same everywhere without the font installed.

| File | Use |
|---|---|
| `logo-wordmark.svg` | Full logo (mark + "Living Evidence" + "Synthesis") on light backgrounds: README, dashboard header, slides |
| `logo-wordmark-dark.svg` | Same, for dark backgrounds |
| `logo-wordmark@3x.png` | PNG of the full logo, for places that don't take SVG |
| `logo-mark.svg` | Mark only, light backgrounds (web app header) |
| `logo-mark-dark.svg` | Mark only, dark backgrounds |
| `logo-mark-mono.svg` | Mark only, black, for one-color printing |
| `logo-mark-512.png` | Mark only, 512 px PNG |
| `favicon.svg` | Browser tab icon (the mockup's 16 px version); switches to the dark colors when the browser is in dark mode |
| `favicon.ico`, `favicon-16.png`, `favicon-32.png` | Tab icons for browsers that don't take SVG |
| `apple-touch-icon.png` | 180 px phone home-screen icon, on white |

Colors: navy #112E45, green #2F9E6E, subtitle #3E5667. Dark versions: white, mint #63D3A0. The dark wordmark's subtitle color (#B9C6CF) is not in the mockup; it was chosen to match.

Font: Hanken Grotesk (Bold for "Living Evidence", Medium for "Synthesis"), SIL Open Font License 1.1.

Web page head:

```html
<link rel="icon" href="/static/logo/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/static/logo/favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="/static/logo/apple-touch-icon.png">
```

README (switches with GitHub's light and dark themes):

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/logo-wordmark-dark.svg">
  <img src="assets/logo/logo-wordmark.svg" alt="Living Evidence Synthesis" width="414">
</picture>
```
