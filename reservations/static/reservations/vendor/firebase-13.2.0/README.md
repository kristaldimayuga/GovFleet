# Firebase JS SDK 13.2.0 (vendored)

The browser builds of Firebase App and Firebase Auth, served locally for the
sign-in page (`accounts/templates/accounts/login.html`). Serving them from
the app means no npm build step and no third-party script at runtime.

| | |
|---|---|
| Package | `firebase@13.2.0` (npm) |
| License | Apache-2.0. The notice is in the `@license` header at the top of each file; the package ships no separate LICENSE file. |
| Source | https://registry.npmjs.org/firebase/-/firebase-13.2.0.tgz |
| Tarball integrity (npm) | `sha512-29ye5F+viPTv48mcljy84ZnwnrYmTTIULrWf3P113SfeTB/USIUZTs8gREreN5PmndQdKs3D06KQUPJIrFeTGw==` (verified) |
| `firebase-app.js` SHA-256 | `a67a49aeb0937561e6405f721cf486dc3085e73763716e8233082417be769d40` |
| `firebase-auth.js` SHA-256 | `f29ff093124d9173c0fce1882d595ebfd4edfb84615fd8d6a55f4579acf3756b` |

The files are copied unmodified from `package/` in the tarball.
`.gitattributes` marks this folder `-text`, so Git never changes line endings
and the hashes above stay valid on Windows checkouts.

## How the page loads them

`firebase-auth.js` imports `https://www.gstatic.com/firebasejs/13.2.0/firebase-app.js`.
The import map in `login.html` maps that URL to the local `firebase-app.js`,
so the browser never contacts gstatic.com.

## Upgrading

1. Read `dist.tarball` and `dist.integrity` from
   `https://registry.npmjs.org/firebase/<version>`.
2. Download the tarball and check that its SHA-512 matches `dist.integrity`.
3. Copy `package/firebase-app.js` and `package/firebase-auth.js` into a new
   `firebase-<version>/` folder.
4. In `accounts/templates/accounts/login.html`, update the import map (both the
   gstatic URL and the local path) and the `data-app-url` / `data-auth-url`
   attributes. `login.js` reads the paths from those attributes and needs no
   change.
5. Update this README with the new version and hashes.
