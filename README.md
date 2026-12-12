# GOTC Preview Studio

An unofficial fan-made tool for previewing game data from *Game of Thrones: Conquest*. Studio runs locally in your browser. It can check for changes between database snapshots, preview equipment and hero stats, export Excel workbooks, and browse downloaded JSON records.

## Database access

**You are responsible for obtaining a valid game database URI to access and use.** The repository contains Studio’s source code and documentation. Obtain any required credentials separately and keep them private.

Studio accepts either a database folder URI or the full HTTP(S) URI to its `StaticData.json` manifest. With a fresh checkout, open **Updates**, paste your URI into **Database URI**, and select **Check and update** to create your first local snapshot. You can also start with an existing snapshot using the `--data` option described below.

## Run on Windows

1. Install Python 3.10 or newer.
2. Open PowerShell in the repository folder and install the dependency.

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. Double-click **Start Studio.cmd**, or run `python app.py`. Studio starts a local server and opens your default browser. Keep the command window open while using Studio and press Ctrl+C to stop it. The default address is `http://127.0.0.1:8765`.

## Test on your phone over Wi-Fi

Double-click **Start LAN Preview.cmd** and connect the phone and PC to the same Wi-Fi. Open the printed address on your phone. To update the database, paste the URI into **Database URI** and tap **Check and update**. Press Ctrl+C or close the launcher window to end LAN preview.

If the launcher selects the wrong adapter, run `python app.py --lan-preview --lan-host YOUR_WIFI_IPV4`. If Windows prompts for network access, allow Python on the **Private** network.

## Preview and export

Enter the short ID, or choose it from **Find an ID**. Enter multiple IDs separated by commas.

| View | Example |
| --- | --- |
| Gear | `conquest7` |
| Trinkets | `ashford2, conquest7` |
| Dragon gear | `terrorofthetundra` |
| Heroes | `edmuretully_lordofriverrun, roslinfrey_roseofthecrossings` |
| Hero decks | `heroic9, mythic9` |

For equipment, each selected level adds a **Value** column to each item's stat table. Stat names stay on one line on desktop, and wide tables scroll horizontally. Half stats from event progressions such as event14.5 appear in red. Linked armories show bonus names and values from `ArmoryPropertyProgressions.json` at fixed collection levels (CL). General gear uses CL 216, trinkets use CL 110, and dragon gear uses CL 134. For decks, choose **Simple** for the starting row and cap milestones or **Detailed** for every star. These previews can also be exported as workbooks.

**Display locale** controls the preview. Workbook values are stored as numbers with explicit percentage, integer, or decimal formats. The receiving Google Sheet's locale controls its separators. **Data notes** report missing values or unavailable localization.

## Browse the snapshot JSON

Open **JSON viewer** and filter the files by name. Search the selected file by record name, ID, or a value in the record. **Readable** lays out fields and nested entries, with a **Game name** column for localization and known references. A dash indicates that no matching game name was found. **Raw JSON** shows the selected record, and **Open full JSON** opens the original file. Use **Open linked record** to follow a known reference and **Back to reference** to return to the source.

## How snapshots and changelogs work

The active snapshot lives in `json_downloaded/` beside the repository by default. Studio reads the manifest and stages the incoming files. It reuses local files whose SHA-256 matches the manifest, checks the sizes and hashes the manifest supplies, and parses the JSON. It compares the staged files with the active snapshot before replacing it. Studio saves a changelog in `snapshot_history/` inside the repository folder, along with the previous snapshot when one exists. **Updates** shows the latest changelog, with per-file results and record-level details where available.

English names use `enUS.txt`, with entries from `Deltas_enUS.txt` taking precedence. When localization is missing, Studio uses readable names derived from the available keys and tables where possible. The JSON Viewer keeps the original value and displays a dash when it cannot resolve a game name.

To select a different local dataset or port, run `python app.py --data "C:\path\to\json_downloaded" --port 8766`. Add `--no-browser` to start only the local server.

## Repository and local files

Use the `gotc_preview_studio` folder as the Git repository root. The default `json_downloaded/` folder stays beside it. The `.gitignore` excludes all `.json` files at any depth, including uppercase extensions, as well as local snapshots, localization files, and `.xlsx` exports. Keep database URIs and credentials out of commits, issues, and screenshots. Git ignore rules apply to untracked files. If any data was already added to Git, remove it from tracking before publishing and check the commit history for copies.

## Use a private HTTPS proxy

Run the regular app with `python app.py --no-browser` and leave it bound to loopback. For a private reverse proxy such as Tailscale Serve, set `GOTC_PUBLIC_ORIGIN` in the app service's environment to the exact HTTPS URL printed by Serve. Studio accepts that hostname and the corresponding browser origin. The proxy controls access to the app, including database updates.

## Credits and rights

This independent fan project has no affiliation with or endorsement from Warner Bros. Games. All rights to *Game of Thrones: Conquest*, its game data, artwork, trademarks, and other game content belong to Warner Bros. Games and the respective rights holders. No copyright infringement is intended.
