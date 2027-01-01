#!/usr/bin/env python3
"""Pipeline aggiornamenti enciclopedie WordPress -> Atom statici su GitHub Pages.

Regole concordate con Gemini e verificate da Muse:
- niente <published> nelle voci di aggiornamento, solo <updated> = modified
- GUID giornaliero: tag:dominio,upd:post-{id}-{YYYY-MM-DD}
- correzioni entro 48h dalla pubblicazione: mai emesse
- hash invariato (testo completo e immagini): modifica invisibile, mai emessa
- piu di 15 aggiornamenti in un giro: evento di massa, stato avanzato senza emettere

Il database di tanks-encyclopedia cade con query pesanti (HTTP 500): scansione
leggera senza content, e content scaricato solo per i singoli post cambiati.
Stato per post: lh = hash leggero (titolo, excerpt, featured media),
fh = hash pieno (testo completo e immagini), calcolato alla prima verifica.
Uso: generate_updates.py [--bootstrap] [--out DIR]
"""
import argparse, hashlib, html, json, os, re, subprocess, time
from datetime import datetime, timedelta, timezone

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SITES = {
    "tanks": ("tanks-encyclopedia.com", "Tank Encyclopedia"),
    "naval": ("naval-encyclopedia.com", "Naval Encyclopedia"),
    "plane": ("plane-encyclopedia.com", "Plane Encyclopedia"),
}
MAX_ENTRIES = 50
BULK_LIMIT = 15
RECENT_DAYS = 14
LIGHT_FIELDS = "id,date_gmt,modified_gmt,title,link,excerpt,featured_media"

def fetch_json(url, tries=3):
    last = None
    for i in range(tries):
        out = subprocess.run(["curl", "-s", "--max-time", "60", "-A", UA,
                              "-H", "Accept: application/json", url],
                             capture_output=True, text=True)
        try:
            return json.loads(out.stdout)
        except Exception as e:
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"fetch fallita dopo {tries} tentativi: {url} ({last})")

def fetch_paged(base):
    posts, page = [], 1
    while True:
        url = f"{base}?per_page=100&page={page}&_fields={LIGHT_FIELDS}"
        batch, total = None, None
        for attempt in range(8):
            out = subprocess.run(["curl", "-s", "-D", "-", "--max-time", "45", "-A", UA,
                                  "-H", "Accept: application/json", url],
                                 capture_output=True, text=True)
            head, _, body = out.stdout.partition("\r\n\r\n")
            if not body:
                head, _, body = out.stdout.partition("\n\n")
            try:
                parsed = json.loads(body)
                if isinstance(parsed, list):
                    batch = parsed
                    m = re.search(r"x-wp-totalpages:\s*(\d+)", head, re.I)
                    total = int(m.group(1)) if m else page
                    break
            except Exception:
                pass
            time.sleep(min(5 * (attempt + 1), 30))
        if batch is None:
            raise RuntimeError(f"pagina {page} non leggibile dopo 8 tentativi: {base}")
        posts += batch
        print(f"  pagina {page}/{total}: {len(posts)} post", flush=True)
        time.sleep(2)
        if page >= total:
            return posts
        page += 1

def clean_text(raw_html):
    text = re.sub(r"<[^>]+>", " ", raw_html or "")
    text = re.sub(r"\[[^\]]*\]", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip().lower()

def light_hash(post):
    h = hashlib.sha256()
    h.update(clean_text(post.get("title", {}).get("rendered", "")).encode())
    h.update(clean_text(post.get("excerpt", {}).get("rendered", "")).encode())
    h.update(str(post.get("featured_media", 0)).encode())
    return h.hexdigest()

def full_hash(post):
    raw = post.get("content", {}).get("rendered", "")
    imgs = sorted(set(re.findall(r'<img[^>]+src="([^"]+)"', raw)))
    h = hashlib.sha256()
    h.update(clean_text(raw).encode())
    h.update(json.dumps(imgs).encode())
    h.update(str(post.get("featured_media", 0)).encode())
    return h.hexdigest()

def parse_dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=timezone.utc)

def make_entry(domain, post, img_url):
    mod = parse_dt(post["modified_gmt"])
    day = mod.strftime("%Y-%m-%d")
    title = html.unescape(re.sub(r"<[^>]+>", "", post["title"]["rendered"])).strip()
    excerpt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", post.get("excerpt", {}).get("rendered", "")))).strip()
    pub = parse_dt(post["date_gmt"]).strftime("%d/%m/%Y")
    body = ""
    if img_url:
        body += f'<p><img src="{html.escape(img_url)}" alt=""/></p>'
    body += (f"<p><em>Pubblicato il {pub} · Aggiornato il {mod.strftime('%d/%m/%Y')}</em></p>"
             f"<p>{html.escape(excerpt)}</p>")
    return {"id": f"tag:{domain},upd:post-{post['id']}-{day}",
            "title": f"[Aggiornato] {title}",
            "link": post["link"] + f"#upd-{day}",
            "updated": mod.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "content": body}

def atom_xml(name, domain, entries, self_url):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    upd = entries[0]["updated"] if entries else now
    parts = ['<?xml version="1.0" encoding="utf-8"?>',
             '<feed xmlns="http://www.w3.org/2005/Atom">',
             f"<title>Aggiornamenti {html.escape(name)}</title>",
             f"<id>{self_url}</id>",
             f'<link rel="self" href="{self_url}"/>',
             f'<link href="https://{domain}/"/>',
             f"<updated>{upd}</updated>"]
    for e in entries:
        parts += ["<entry>",
                  f"<title>{html.escape(e['title'])}</title>",
                  f"<id>{e['id']}</id>",
                  f'<link href="{html.escape(e["link"])}"/>',
                  f"<updated>{e['updated']}</updated>",
                  f'<content type="html">{html.escape(e["content"])}</content>',
                  "</entry>"]
    parts.append("</feed>")
    return "\n".join(parts)

def media_url(api_base, media_id):
    if not media_id:
        return None
    try:
        m = fetch_json(f"{api_base.replace('/posts', '/media')}/{media_id}?_fields=source_url")
        return m.get("source_url")
    except Exception:
        return None

def build_live_tanks(out_dir, base_url):
    """Feed vivo di Tank Encyclopedia dalla REST: ultimi 20 post per data di
    pubblicazione, con published vera. Sostituisce RSS-Bridge (sola home,
    10 riquadri) e FetchRSS (finestra di circa 4 voci). Senza stato: FreshRSS
    deduplica per GUID stabile tag:dominio,post-{id}."""
    domain = "tanks-encyclopedia.com"
    api = f"https://{domain}/wp-json/wp/v2/posts"
    posts = fetch_json(f"{api}?per_page=20&orderby=date&order=desc&_fields={LIGHT_FIELDS}")
    entries = []
    for p in posts:
        pub = parse_dt(p["date_gmt"])
        mod = parse_dt(p["modified_gmt"])
        title = html.unescape(re.sub(r"<[^>]+>", "", p["title"]["rendered"])).strip()
        excerpt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", p.get("excerpt", {}).get("rendered", "")))).strip()
        img = media_url(api, p.get("featured_media"))
        body = ""
        if img:
            body += f'<p><img src="{html.escape(img)}" alt=""/></p>'
        body += f"<p>{html.escape(excerpt)}</p>"
        entries.append({"id": f"tag:{domain},post-{p['id']}",
                        "title": title,
                        "link": p["link"],
                        "published": pub.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "updated": mod.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "content": body})
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    upd = entries[0]["updated"] if entries else now
    self_url = f"{base_url}/live-tanks.atom"
    parts = ['<?xml version="1.0" encoding="utf-8"?>',
             '<feed xmlns="http://www.w3.org/2005/Atom">',
             "<title>Tank Encyclopedia (vivo)</title>",
             f"<id>{self_url}</id>",
             f'<link rel="self" href="{self_url}"/>',
             f'<link href="https://{domain}/"/>',
             f"<updated>{upd}</updated>"]
    for e in entries:
        parts += ["<entry>",
                  f"<title>{html.escape(e['title'])}</title>",
                  f"<id>{e['id']}</id>",
                  f'<link href="{html.escape(e["link"])}"/>',
                  f"<published>{e['published']}</published>",
                  f"<updated>{e['updated']}</updated>",
                  f'<content type="html">{html.escape(e["content"])}</content>',
                  "</entry>"]
    parts.append("</feed>")
    xml = "\n".join(parts)
    path = os.path.join(out_dir, "live-tanks.atom")
    old = open(path).read() if os.path.exists(path) else None
    if old != xml:
        open(path, "w").write(xml)
    print(f"live-tanks: {len(entries)} voci", flush=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bootstrap", action="store_true")
    ap.add_argument("--out", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()
    state_path = os.path.join(args.out, "updates-state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}
    base_url = "https://fda81.github.io/static-feeds"
    for key, (domain, name) in SITES.items():
        try:
            process_site(key, domain, name, state, state_path, args, base_url)
        except Exception as e:
            print(f"{key}: ERRORE, sito saltato, ritenta al prossimo giro: {e}", flush=True)
    try:
        build_live_tanks(args.out, base_url)
    except Exception as e:
        print(f"live-tanks: ERRORE, ritenta al prossimo giro: {e}", flush=True)
    print("fatto")

def process_site(key, domain, name, state, state_path, args, base_url):
        api = f"https://{domain}/wp-json/wp/v2/posts"
        st = state.setdefault(key, {"posts": {}, "entries": []})
        recent = fetch_json(f"{api}?per_page=50&orderby=modified&order=desc&_fields={LIGHT_FIELDS}")
        if args.bootstrap or not st["posts"]:
            all_posts = fetch_paged(api)
            for p in all_posts:
                st["posts"][str(p["id"])] = {"m": p["modified_gmt"], "lh": light_hash(p), "fh": None}
            cutoff = datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)
            init = []
            for p in recent:
                mod, pub = parse_dt(p["modified_gmt"]), parse_dt(p["date_gmt"])
                if mod >= cutoff and (mod - pub) >= timedelta(hours=48):
                    init.append(make_entry(domain, p, media_url(api, p.get("featured_media"))))
            st["entries"] = init[:MAX_ENTRIES]
            print(f"{key}: bootstrap su {len(all_posts)} post, voci iniziali {len(st['entries'])}")
        else:
            candidates = []
            for p in recent:
                pid = str(p["id"])
                cur = st["posts"].get(pid)
                lh = light_hash(p)
                if cur is None:
                    st["posts"][pid] = {"m": p["modified_gmt"], "lh": lh, "fh": None}
                    continue
                if cur["m"] == p["modified_gmt"]:
                    continue
                full = fetch_json(f"{api}/{pid}")
                fh = full_hash(full)
                changed = (fh != cur["fh"]) if cur.get("fh") else (lh != cur["lh"])
                st["posts"][pid] = {"m": p["modified_gmt"], "lh": lh, "fh": fh}
                if not changed:
                    continue
                mod, pub = parse_dt(p["modified_gmt"]), parse_dt(p["date_gmt"])
                if (mod - pub) < timedelta(hours=48):
                    continue
                candidates.append((p, full))
            if len(candidates) > BULK_LIMIT:
                print(f"{key}: EVENTO DI MASSA, {len(candidates)} modifiche assorbite senza emissione")
            elif candidates:
                new_entries = [make_entry(domain, p, media_url(api, p.get("featured_media"))) for p, _ in candidates]
                seen = {e["id"] for e in new_entries}
                st["entries"] = (new_entries + [e for e in st["entries"] if e["id"] not in seen])[:MAX_ENTRIES]
                print(f"{key}: aggiornamenti emessi {len(new_entries)}")
            else:
                print(f"{key}: nessun aggiornamento vero")
        xml = atom_xml(name, domain, st["entries"], f"{base_url}/updates-{key}.atom")
        path = os.path.join(args.out, f"updates-{key}.atom")
        old = open(path).read() if os.path.exists(path) else None
        if old != xml:
            open(path, "w").write(xml)
        json.dump(state, open(state_path, "w"), indent=1, ensure_ascii=False)
        print(f"{key}: stato salvato per sito", flush=True)

if __name__ == "__main__":
    main()
