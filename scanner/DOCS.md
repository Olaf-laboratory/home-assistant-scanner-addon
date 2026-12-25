# OLAF – Scanner

Scan from your network printer/scanner straight to PDF in Home Assistant.

## Quick start

1. Open the **Configuration** tab and fill in **scanner_ip** – the IP address of your printer/scanner
   (best give it a fixed address in your router).
2. **Start** the add-on and open **Scanner** in the sidebar.
3. Put a page on the glass, choose colour and resolution and press **Scan glass**
   (or **Scan feeder** for a stack of pages in the document feeder).
4. The PDF appears in the list – **Open**, **Download**, **To NAS** or **Delete**.
   It is also saved in **Media → My media → scans**.

If the printer is off, the add-on waits up to 10 minutes – just switch it on.

## Options

| Option | Meaning |
|---|---|
| `scanner_ip` | IP address of the scanner. Used to find it (HP via HPLIP, others via eSCL/AirScan). |
| `device` | Optional. Exact SANE device name, if the automatic choice is wrong (see the list under *Scanner:* on the page). |
| `default_mode` | Colour / Gray / Lineart (text). |
| `default_resolution` | 300 dpi is good for documents, 600 for photos. |
| `paper_size` | Page size of the PDF (A4, Letter, Legal). |
| `keep_days` | Scans older than this are deleted automatically. `0` = keep forever. |
| `output_folder` | Folder in `/media`. |
| `timezone` | Used for file names, e.g. `Europe/Prague`. |
| `nas_*` | Optional copy to a Windows/Samba share (NAS). `nas_power_switch` is an optional HA switch that powers the NAS on (e.g. Wake-on-LAN) – the add-on switches it off again after `nas_off_minutes`. |

## Use from automations

The add-on has a small HTTP API on port 8399 inside the Home Assistant network.
Example `rest_command` (the host name is shown on the add-on page under *Hostname*,
usually `local-olaf-scanner`):

```yaml
rest_command:
  scan_glass:
    url: "http://local-olaf-scanner:8399/scan?source=flatbed&mode=Color&resolution=300"
    method: POST
```

`GET /status` returns the current state and the last file.

Full guide: https://github.com/Olaf-laboratory/home-assistant-scanner-addon
