# Maintain the documentation

Edit guides in `docs/`. The [guide index](index.md) sets the order, topic groups and link labels in the Wiki. Add each new guide once as a bullet under a second-level heading. Use unique lowercase filenames, relative Markdown links and simple heading anchors. Include meaningful alternative text. Use synthetic data, neutral service names and empty credentials. Store reusable configuration in `docs/examples/`. Review every screenshot at full size.

## Build the Wiki

1. On a development workstation in the repository root, use Python 3.11 or later. Run `python3 tools/wiki.py` to check the current files. Check the README, source links, screenshots, changelog, security and contributor pages. Keep the [MIT notice](../LICENSE) with the source.
2. Commit reviewed changes. From a clean checkout run the command below. Choose a new output directory outside the checkout. Use HTTPS addresses without credentials.

   ```sh
   python3 tools/wiki.py \
     --out ../wiki-build \
     --github https://github.com/Warc0ck/insightarr
   ```

   The command writes the GitHub Wiki to `../wiki-build/github/` without network access. Images and downloads use the exact source commit. For a different project, use its own repository URL. An optional `--gitea` URL produces a separate output for that host.
3. To include a local browser preview, install `markdown-it-py` in a separate Python environment and append `--html` to the build command. Open `preview/Home.html` locally. The preview copies linked examples and images. Repository links open the relevant host. It approximates the layout and does not check live GitHub access.
4. Review the generated diff, links and navigation on desktop, phone and tablet. Check both orientations, keyboard, touch and zoom. Treat physical-device results separately. Repeat after any correction.

## Updating a Wiki

Use only the authorized target. Verify that the exact source revision is available there. Fetch the wiki repository, check for concurrent edits and preserve unrelated files. Review generated pages and `_Sidebar.md` before a normal fast-forward push. If the wiki is empty, create Home first. Check each published page and asset against the build. Record the source and wiki revisions separately.

To roll back, revert the affected wiki commit on top of current history, preserving unrelated changes. Revert the corresponding documentation change in the source and regenerate before the next update. Never edit generated pages as a permanent fix. The repository and its wiki have separate Git histories. A push mirror can also attempt to sync a wiki. Check both destinations before enabling any mirror.
