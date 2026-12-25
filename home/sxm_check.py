#!/usr/bin/env python3
# Read-only check, run once on the hub Mac: how this Sonos system plays SiriusXM channels.
# It only asks the speakers and Home Assistant questions. Nothing is played, saved or changed.
import concurrent.futures, html, json, os, re, socket, sys, urllib.request
import xml.etree.ElementTree as ET

HA = "http://192.168.68.20"
NET = [f"192.168.{a}.{b}" for a in range(68, 72) for b in range(1, 255)]


def soap(ip, path, service, action, args=""):
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="urn:schemas-upnp-org:service:{service}:1">{args}</u:{action}></s:Body></s:Envelope>')
    r = urllib.request.Request(f"http://{ip}:1400{path}", data=body.encode(), headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"urn:schemas-upnp-org:service:{service}:1#{action}"'})
    return urllib.request.urlopen(r, timeout=15).read().decode("utf-8", "replace")


def open_1400(ip):
    try:
        socket.create_connection((ip, 1400), 0.7).close()
        return ip
    except OSError:
        return None


def field(xml, tag):
    for e in ET.fromstring(xml).iter():
        if e.tag.split("}")[-1] == tag:
            return e.text or ""
    return ""


def hide(t):   # keep account details out of what gets shared
    return re.sub(r"(#Svc\d+-)[^<\s]*", r"\1(hidden)", t)


def service_line(ip):
    d = ET.fromstring(field(soap(ip, "/MusicServices/Control", "MusicServices", "ListAvailableServices"), "AvailableServiceDescriptorList"))
    for s in d.iter():
        if s.tag.split("}")[-1] == "Service" and "sirius" in s.get("Name", "").lower():
            p = next((x for x in s if x.tag.split("}")[-1] == "Policy"), None)
            return f'{s.get("Name")} id={s.get("Id")} auth={p.get("Auth") if p is not None else "?"} caps={s.get("Capabilities")} at={s.get("SecureUri")}'
    return "SiriusXM not in the list"


def favourites(ip):
    x = field(soap(ip, "/MediaServer/ContentDirectory/Control", "ContentDirectory", "Browse",
                   "<ObjectID>FV:2</ObjectID><BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter>"
                   "<StartingIndex>0</StartingIndex><RequestedCount>200</RequestedCount><SortCriteria></SortCriteria>"), "Result")
    out = []
    for it in ET.fromstring(x):
        g = {e.tag.split("}")[-1]: (e.text or "") for e in it}
        if "sid=37" in g.get("res", "") or re.match(r"\s*ch\s*\d", g.get("title", ""), re.I):
            out.append(g)
    return out


def main():
    print("Looking for the speakers...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(128) as ex:
        ips = [i for i in ex.map(open_1400, sys.argv[1:] or NET) if i]
    print("SPEAKERS", len(ips))
    for name, fn in (("SERVICE", service_line), ("FAVORITES", favourites)):
        err = "no speaker answered"
        for ip in ips:
            try:
                r = fn(ip)
            except Exception as x:
                err = repr(x)
                continue
            if name == "SERVICE":
                print("SERVICE", r)
            else:
                print("FAVORITES", len(r))
                for g in r[:3]:
                    print(" ", g.get("title"), "|", g.get("res"))
                if r:
                    print("  META", hide(html.unescape(r[0].get("resMD", "")))[-330:])
            break
        else:
            print(name, "problem:", err)
    try:
        env = dict(l.strip().split("=", 1) for l in open(os.path.expanduser("~/nowplaying/secrets.env")) if "=" in l)
        r = urllib.request.Request(HA + "/api/states/sensor.sxm_stations", headers={"Authorization": "Bearer " + env["HA_TOKEN"].strip()})
        a = json.load(urllib.request.urlopen(r, timeout=15))["attributes"]
        print("GUIDE", len(a["stations"]), "channels; fields", a.get("fields"))
    except Exception as x:
        print("GUIDE problem:", type(x).__name__)
    print("CHECK DONE")


if __name__ == "__main__":
    main()
