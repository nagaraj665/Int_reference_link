import re
import logging
from lxml import etree
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog
except Exception:
    tk = None
    filedialog = None

CONFIG = {
    "log_file": "reference_report.log",
    "output_file": "linked_output.xml"
}

logging.basicConfig(
    filename=CONFIG["log_file"],
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)


def _set_log_file(path):
    """Reconfigure root logger to write to a per-file report path."""
    for h in list(logging.root.handlers):
        logging.root.removeHandler(h)

    fh = logging.FileHandler(path, encoding='utf-8')
    fh.setLevel(logging.INFO)
    fh.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
    logging.root.addHandler(fh)

    ch = logging.StreamHandler()
    ch.setLevel(logging.ERROR)
    ch.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    logging.root.addHandler(ch)

STOP_WORDS = {
    "In","From","By","Between","Since","During",
    "May","June","July","August","September",
    "October","November","December","Spring",
    "January","February","March","April",
    "Survey","Order","Policy","Statistics",
    "Center","Office","Rights"
}

def normalize(text):
    return re.sub(r'[^a-z0-9]', '', text.lower())

def extract_year(entry):
    raw = entry.xpath(".//*[local-name()='pubdate']/text() | .//*[local-name()='date']/text()")
    if not raw:
        return None

    text = raw[0]
    match = re.search(r'\d{4}[a-z]?', text)
    return match.group(0) if match else None

def extract_authors(entry):

    authors = []

    for person in entry.xpath(".//*[local-name()='personname']"):

        surname = person.xpath("./*[local-name()='surname']/text()")
        other = person.xpath("./*[local-name()='othername']/text()")

        full = ""

        if surname:
            full += surname[0]

        if other and len(other[0]) > 2:
            full += " " + other[0]

        if full:
            authors.append(normalize(full))

    return authors


def build_index(root):

    bibliography = root.xpath("//*[local-name()='bibliography']")
    if not bibliography:
        raise Exception("No bibliography section found")

    bib_root = bibliography[0]
    entries = bib_root.xpath(".//*[local-name()='bibliomixed']")

    index = {}

    for entry in entries:

        xml_id = entry.get("{http://www.w3.org/XML/1998/namespace}id")
        if not xml_id:
            continue

        authors = extract_authors(entry)
        year = extract_year(entry)

        if not authors or not year:
            continue

        full_key = normalize("".join(authors) + year)
        index[full_key] = xml_id

        for a in authors:
            key = normalize(a + year)
            index.setdefault(key, xml_id)

    logging.info(f"Bibliography entries indexed: {len(index)}")

    return index, bib_root

CITATION_PATTERN = re.compile(
    r'\(([A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?(?:\s+and\s+[A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?|,\s*[A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?|,\s*and\s+[A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?)*(?:\s+et\s+al\.?)?)\s+(\d{4}[a-z]?)\)?'
)

SEMICOLON_CITATION_PATTERN = re.compile(
    r';\s*([A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?(?:\s+and\s+[A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?|,\s*[A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?|,\s*and\s+[A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+)?)*(?:\s+et\s+al\.?)?)\s+(\d{4}[a-z]?)\)?'
)

def link_text(text, index, used_refs, unmatched_seen):
    def repl_inline(match):
        author_part, year = match.groups()
        first = author_part.split()[0]
        if first in STOP_WORDS or len(first) < 3:
            return match.group(0)
        author_part_clean = re.sub(r'\s+et\s+al\.?$', '', author_part)
        authors = re.split(r' and |, ', author_part_clean)
        key = normalize("".join(authors) + year)
        if key not in index:
            key = normalize(authors[0] + year)
        if key in index:
            xml_id = index[key]
            used_refs.add(xml_id)
            return f'{author_part} (~~~LINK_START~~~bib/{xml_id}~{year}~~~LINK_END~~~)'
        msg = f"{author_part} {year}"
        if msg not in unmatched_seen:
            logging.warning(f"Unmatched citation: {msg}")
            unmatched_seen.add(msg)
        return match.group(0)

    INLINE_CITATION_PATTERN = re.compile(
        r'([A-Z][A-Za-z\-]+(?:\s+(?:and\s+)?[A-Z][A-Za-z\-]+)*)\s*\((\d{4}[a-z]?)\)'
    )

    def repl(match):

        author_part, year = match.groups()

        first = author_part.split()[0]
        if first in STOP_WORDS or len(first) < 3:
            return match.group(0)

        author_part_clean = re.sub(r'\s+et\s+al\.?$', '', author_part)
        
        authors = re.split(r' and |, ', author_part_clean)
        key = normalize("".join(authors) + year)

        if key not in index:
            key = normalize(authors[0] + year)

        if key in index:
            xml_id = index[key]
            used_refs.add(xml_id)
            return f'(~~~LINK_START~~~bib/{xml_id}~{author_part} {year}~~~LINK_END~~~)'

        msg = f"{author_part} {year}"
        if msg not in unmatched_seen:
            logging.warning(f"Unmatched citation: {msg}")
            unmatched_seen.add(msg)

        return match.group(0)

    def repl_semi(match):
        """Replacement function for semicolon-preceded citations."""
        author_part, year = match.groups()

        first = author_part.split()[0]
        if first in STOP_WORDS or len(first) < 3:
            return match.group(0)

        author_part_clean = re.sub(r'\s+et\s+al\.?$', '', author_part)
        
        authors = re.split(r' and |, ', author_part_clean)
        key = normalize("".join(authors) + year)

        if key not in index:
            key = normalize(authors[0] + year)

        if key in index:
            xml_id = index[key]
            used_refs.add(xml_id)
            full_match = match.group(0)
            has_closing_paren = full_match.rstrip().endswith(')')
            closing = ')' if has_closing_paren else ''
            return f'; ~~~LINK_START~~~bib/{xml_id}~{author_part} {year}~~~LINK_END~~~{closing}'

        msg = f"{author_part} {year}"
        if msg not in unmatched_seen:
            logging.warning(f"Unmatched citation: {msg}")
            unmatched_seen.add(msg)

        return match.group(0)

    text = CITATION_PATTERN.sub(repl, text)
    text = SEMICOLON_CITATION_PATTERN.sub(repl_semi, text)
    text = INLINE_CITATION_PATTERN.sub(repl_inline, text)
    return text

def unescape_link_entities(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        data = f.read()

    import re
    pattern = r'\(~~~LINK_START~~~bib/([^~]+)~([^~]+)~~~LINK_END~~~\)'
    replacement = r'(<link role="bib" linkend="\1">\2</link>)'
    data = re.sub(pattern, replacement, data)

    pattern_semi = r'; ~~~LINK_START~~~bib/([^~]+)~([^~]+)~~~LINK_END~~~'
    replacement_semi = r'; <link role="bib" linkend="\1">\2</link>'
    data = re.sub(pattern_semi, replacement_semi, data)

    pattern_sep = r'([A-Z][A-Za-z\-]+(?:(?:\s+(?:and|of|von|van|de|da))\s*[A-Z][A-Za-z\-]+)*(?:\s+et\s+al\.?)?)\s*<link\s+role="bib"\s+linkend="([^"]+)">(\d{4}[a-z]?)</link>'
    replacement_sep = r'<link role="bib" linkend="\2">\1 \3</link>'
    data = re.sub(pattern_sep, replacement_sep, data)

    pattern_sep_semi = r';\s+([A-Z][A-Za-z\-]+(?:(?:\s+(?:and|of|von|van|de|da))\s*[A-Z][A-Za-z\-]+)*(?:\s+et\s+al\.?)?)\s*<link\s+role="bib"\s+linkend="([^"]+)">(\d{4}[a-z]?)</link>'
    replacement_sep_semi = r'; <link role="bib" linkend="\2">\1 \3</link>'
    data = re.sub(pattern_sep_semi, replacement_sep_semi, data)

    def _to_hex_entities(s: str) -> str:
        parts = []
        for ch in s:
            if ord(ch) > 127:
                parts.append(f"&#x{ord(ch):x};")
            else:
                parts.append(ch)
        return ''.join(parts)

    data = _to_hex_entities(data)

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(data)


def collapse_links_in_file(file_path: str):
    """Collapse author + year pattern (Author <link>Year</link>) into
    a single link covering both (i.e. <link>Author Year</link>).

    This operates on the final output XML file as text and is intentionally
    run as a separate optional post-processing step to avoid interfering
    with the core linking logic.
    """

    with open(file_path, 'r', encoding='utf-8') as f:
        data = f.read()

    pattern = re.compile(
        r'((?:[A-Z][a-z]*(?:\s+(?:and|et\s+al\.?))?)+)\s+<link\s+role="bib"\s+linkend="([^"]+)">(\d{4}[a-z]?)</link>'
    )

    def _repl(m):
        authors = m.group(1).strip()
        xmlid = m.group(2)
        year = m.group(3)
        return f'<link role="bib" linkend="{xmlid}">{authors} {year}</link>'

    new_data = pattern.sub(_repl, data)

    if new_data != data:
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(new_data)


def process(root, index, bib_root, used_refs, unmatched_seen):

    nodes = root.xpath("//*[not(ancestor::bibliography)]")

    for elem in nodes:

        if elem.text:
            elem.text = link_text(elem.text, index, used_refs, unmatched_seen)

        if elem.tail:
            elem.tail = link_text(elem.tail, index, used_refs, unmatched_seen)

        for child in elem:
            if hasattr(child, 'tail') and child.tail:
                child.tail = link_text(child.tail, index, used_refs, unmatched_seen)


def process_file(file_path: str, collapse: bool = False):
    """Process a single XML file and write output and per-file report.

    By default this will run the optional collapse post-step so the
    author + year become a single linked element. Pass `collapse=False`
    to preserve the original behaviour (link year only).
    """
    p = Path(file_path)

    report_path = str(p) + "_ref_report.log"
    _set_log_file(report_path)

    parser = etree.XMLParser(recover=True)
    tree = etree.parse(str(p), parser)
    root = tree.getroot()

    index, bib_root = build_index(root)

    used_refs = set()
    unmatched_seen = set()

    process(root, index, bib_root, used_refs, unmatched_seen)

    unused = set(index.values()) - used_refs
    for ref in unused:
        logging.debug(f"Uncited bibliography entry (suppressed): {ref}")

    output_path = p.with_name(p.stem + "_ref_converted.xml")

    tree.write(str(output_path), encoding="utf-8", xml_declaration=True)
    unescape_link_entities(str(output_path))

    if collapse:
        collapse_links_in_file(str(output_path))

    print(f"Processed: {p.name} -> {output_path.name} (report: {Path(report_path).name})")


def run(file=None):
    """Run processing for a single file (backwards compatible)."""
    if file:
        process_file(file, collapse=True)
    else:
        raise Exception("No input file provided to run(). Use GUI mode or pass a filename.")

if __name__ == "__main__":
    import sys

    collapse = False
    args = [a for a in sys.argv[1:]]
    if '--collapse' in args:
        collapse = True
        args.remove('--collapse')

    if len(args) > 0:
        for fp in args:
            process_file(fp, collapse=collapse)
    else:
        if filedialog is None:
            print("GUI not available (tkinter missing). Please provide file paths as arguments.")
            sys.exit(1)

        root = tk.Tk()
        root.withdraw()
        files = filedialog.askopenfilenames(title='Select XML files', filetypes=[('XML files', '*.xml')])
        if not files:
            print('No files selected.')
            sys.exit(0)

        for fp in files:
            process_file(fp, collapse=False)
