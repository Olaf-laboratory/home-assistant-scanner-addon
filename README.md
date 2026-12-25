<p align="center"><img src="docs/scanner-icon.png" width="120" alt="OLAF – Scanner"></p>

# 🖨️ OLAF – Scanner for Home Assistant

[![Add repository to my Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FOlaf-laboratory%2Fhome-assistant-scanner-addon)

**Scan from your network printer/scanner to PDF – one tap in Home Assistant, no PC, no vendor app, no cloud.**

- 📄 **Scan glass** or **Scan feeder** (multi-page PDF from the document feeder)
- 🎨 Colour, grey or text mode, 150–1200 dpi, A4 / Letter / Legal
- 📂 PDFs in **Media → My media**, open or download them from the page on your phone
- 🗑️ Old scans are deleted automatically after N days (or never)
- 💾 Optional **copy to a NAS** (SMB) – it can even switch the NAS on and off again
- 🤖 Small HTTP API – start a scan from a button, an automation or a voice command

## Which scanners work?

The add-on uses [SANE](http://www.sane-project.org/) with two backends:

| Backend | Scanners |
|---|---|
| **sane-airscan** (eSCL / WSD) | Most network printers/scanners sold in the last ~10 years – the ones that work with AirPrint/“Mopria scan”: HP, Canon, Epson, Brother, Kyocera, Xerox, Ricoh… |
| **HPLIP** + HP plugin | HP printers, also older ones without eSCL (the proprietary HP scan plugin is installed automatically) |

The scanner must be connected to the **network** (Ethernet or Wi-Fi). USB scanners are not supported.

## Install

1. Click the blue **Add repository** button above (or *Settings → Add-ons → Add-on store → ⋮ → Repositories* and paste
   `https://github.com/Olaf-laboratory/home-assistant-scanner-addon`).
2. Install **OLAF – Scanner**.
3. In **Configuration** set **scanner_ip** to the IP address of your printer (give it a fixed IP in your router).
4. **Start** the add-on, switch on **Show in sidebar** and open **Scanner**.

## Use

1. Put a page on the glass (or a stack in the feeder).
2. Choose colour and resolution – **300 dpi** for documents, **600 dpi** for photos.
3. Press **Scan glass** / **Scan feeder**. If the printer is asleep or off, the add-on waits up to 10 minutes.
4. The new PDF is at the top of the list: **Open**, **Download**, **To NAS**, **Delete**.

Under *Scanner:* on the page you can see which device was found and choose another one (e.g. HPLIP vs. eSCL)
or **Search again**.

## Options

| Option | Default | Meaning |
|---|---|---|
| `scanner_ip` | – | IP of the scanner |
| `device` | auto | Exact SANE device, only if the automatic choice is wrong |
| `default_mode` | Color | Color / Gray / Lineart |
| `default_resolution` | 300 | dpi |
| `paper_size` | A4 | A4 / Letter / Legal |
| `keep_days` | 30 | Delete scans older than this, `0` = never |
| `output_folder` | scans | Folder in `/media` |
| `timezone` | Europe/London | For file names |
| `nas_enabled`, `nas_host`, `nas_share`, `nas_folder`, `nas_user`, `nas_password` | off | Copy to an SMB share |
| `nas_power_switch`, `nas_off_minutes` | – / 2 | Optional HA switch that powers the NAS; switched off again after N minutes |

## Automations & voice

Start a scan from anywhere in Home Assistant with a `rest_command`
(host name `local-olaf-scanner` when installed from this repository – see *Hostname* on the add-on page):

```yaml
rest_command:
  scan_glass:
    url: "http://local-olaf-scanner:8399/scan?source=flatbed&mode=Color&resolution=300"
    method: POST
  scan_feeder:
    url: "http://local-olaf-scanner:8399/scan?source=adf&mode=Gray&resolution=300"
    method: POST
```

Then add a button to a dashboard (`tap_action: perform-action → rest_command.scan_glass`) or use it in an automation.
`GET /status` returns `busy`, `phase`, `last_file` and `last_error`; `GET /list` lists the PDFs.
The API is reachable only from inside Home Assistant.

## Troubleshooting

| Problem | Fix |
|---|---|
| *No scanner found* | Check `scanner_ip`, that the printer is on and in the same network. Press **Search again**. |
| Scan starts but no page | Choose the other device under *Scanner:* (HPLIP ↔ eSCL). Some HP printers scan only with HPLIP. |
| *Scan feeder* says the feeder is empty | Push the paper in until the printer detects it. |
| *Text* mode not supported | Use *Black & white (grey)* – some eSCL scanners only do colour/grey. |
| Copy to NAS fails | Check share name, user and password; the share must allow SMB2/3. |

The add-on log (*Add-on → Log*) shows what was detected and every scan.

## Tested

| Scanner | Connection | Result |
|---|---|---|
| HP LaserJet M1536dnf MFP | Ethernet, HPLIP + plugin | ✔ auto-detected via HPLIP, glass 17 s and feeder 20 s (colour, 300 dpi) |

The eSCL path (sane-airscan) is included for other brands but has **not been tested with a real eSCL scanner yet** – feedback welcome.
Tested on an Intel NUC (amd64). Raspberry Pi (aarch64) is included but **not tested yet**.
Other models: please tell me in [Issues](https://github.com/Olaf-laboratory/home-assistant-scanner-addon/issues)
whether yours works – I'll add it to the table.

## Credits & licenses

- [SANE](http://www.sane-project.org/), [sane-airscan](https://github.com/alexpevzner/sane-airscan) – GPL
- [HPLIP](https://developers.hp.com/hp-linux-imaging-and-printing) – the HP scan plugin is proprietary, downloaded from HP's official mirror during the build under HP's licence
- [img2pdf](https://gitlab.mister-muffin.de/josch/img2pdf) – LGPL

## More projects by OLAF

See all projects on my profile: **[github.com/Olaf-laboratory](https://github.com/Olaf-laboratory)**

## Author

**OLAF** – [github.com/Olaf-laboratory](https://github.com/Olaf-laboratory)

## License

MIT – see [LICENSE](LICENSE) (applies to the add-on code; third-party components keep their own licences).
