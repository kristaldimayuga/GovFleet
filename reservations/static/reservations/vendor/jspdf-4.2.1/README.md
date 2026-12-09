# jsPDF 4.2.1 (vendored)

Browser (UMD) build served locally so trip tickets and reports work without
a CDN. Exposes `window.jspdf.jsPDF`. Used by `reservations/pdf.js`.

| | |
|---|---|
| Package | `jspdf@4.2.1` (npm) |
| License | MIT — see `LICENSE` |
| Source | https://registry.npmjs.org/jspdf/-/jspdf-4.2.1.tgz |
| Tarball integrity (npm) | `sha512-YyAXyvnmjTbR4bHQRLzex3CuINCDlQnBqoSYyjJwTP2x9jDLuKDzy7aKUl0hgx3uhcl7xzg32agn5vlie6HIlQ==` (verified) |
| `jspdf.umd.min.js` SHA-256 | `e6551fcdc32f09d6853b2c5126d18d01d9447e0da618a41a11ebeee0f6c20d54` |

Files are copied unmodified from the package tarball (`dist/jspdf.umd.min.js`,
`LICENSE`). GovFleet uses only the core drawing API (text, lines, rectangles,
pages); jsPDF's optional HTML-rendering add-ons (html2canvas, DOMPurify,
canvg) are not used or shipped. To upgrade, download the new tarball, verify
it against `dist.integrity` from `https://registry.npmjs.org/jspdf/<version>`,
copy the two files into a new versioned folder, and update the `<script>`
paths in the templates that load it.
