#!/usr/bin/env python3
"""
Download label images for all TTB IDs in whiskeyindex.csv

This script can be run manually or in automation to download TTB COLA label images.
It reads unique TTB IDs from _data/whiskeyindex.csv and downloads the front and back
label images for each one.

Usage:
    # Download all TTB IDs
    python3 .github/scripts/download_ttb_labels.py
    
    # Download a specific TTB ID
    python3 .github/scripts/download_ttb_labels.py --ttbid 24002001000457
    
    # Download with options
    python3 .github/scripts/download_ttb_labels.py --limit 10 --skip-existing

Options:
    --ttbid TTBID     Download labels for a specific TTB ID only
    --limit N         Only process the first N TTB IDs (for testing)
    --skip-existing   Reuse verified downloads (default)
    --no-skip-existing Re-download all TTB IDs even if they exist
    --help           Show this help message
"""

import csv
import html as html_module
import http.client
import io
import re
import sys
import time
import urllib.parse
import urllib.request
import http.cookiejar
import ssl
import argparse
from pathlib import Path

from PIL import Image

from label_state import OCR_HEADER, download_complete, load_state, save_state, valid_image

# Base URLs
TTB_BASE_URL = "https://ttbonline.gov/colasonline"
DETAIL_URL = f"{TTB_BASE_URL}/viewColaDetails.do?action=publicFormDisplay&ttbid="
ATTACHMENT_URL = f"{TTB_BASE_URL}/publicViewAttachment.do"

# Create SSL context that doesn't verify certificates (TTB has cert issues)
ssl_context = ssl._create_unverified_context()

# Create cookie jar for session management
cookie_jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(cookie_jar),
    urllib.request.HTTPSHandler(context=ssl_context)
)
urllib.request.install_opener(opener)

def get_unique_ttbids(csv_file):
    """Extract unique TTB IDs from the CSV file."""
    ttbids = set()
    with open(csv_file, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            ttbid = row.get('TTB_ID', '').strip()
            if ttbid:
                ttbids.add(ttbid)
    return sorted(ttbids)

def download_file(url, output_path):
    """Download a file from URL to output_path using session cookies."""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
    }
    
    req = urllib.request.Request(url, headers=headers)
    
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            data = response.read()
            with Image.open(io.BytesIO(data)) as image:
                image.load()
            staging = output_path.with_suffix(".jpg.part")
            try:
                staging.write_bytes(data)
                staging.replace(output_path)
            finally:
                staging.unlink(missing_ok=True)
            return True
    except (OSError, http.client.HTTPException, Image.DecompressionBombError) as e:
        print(f"  Error downloading: {e}")
        return False

def extract_label_images_and_metadata(ttbid):
    """Extract label image filenames and metadata from TTB page and establish session."""
    url = DETAIL_URL + ttbid
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
    }
    
    req = urllib.request.Request(url, headers=headers)
    
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            html = response.read().decode('utf-8', errors='ignore')
            
            # Check for captcha - if detected, we're blocked
            if 'captcha' in html.lower() or 'recaptcha' in html.lower():
                print(f"\n{'='*60}")
                print(f"⚠️  CAPTCHA DETECTED - Machine is blocked!")
                print(f"{'='*60}")
                print(f"The TTB website has returned a captcha challenge.")
                print(f"Processing has been stopped to avoid further blocking.")
                print(f"Please wait before running another batch.")
                print(f"{'='*60}\n")
                # Return a special value to signal captcha
                return 'CAPTCHA_DETECTED', {}
            
            # Find image URLs in the HTML
            # Look for publicViewAttachment.do?filename=...&filetype=l
            images = []
            
            # Simple pattern matching for label images
            # Match both &amp; (HTML entity) and & (raw)
            pattern = r'publicViewAttachment\.do\?filename=([^"&]+)&(?:amp;)?filetype=l'
            matches = re.findall(pattern, html)
            
            for filename in dict.fromkeys(map(urllib.parse.unquote, matches)):
                # Decode HTML entities and URL encoding
                images.append(filename)
            
            # Extract metadata from the page
            metadata = {}
            
            # Extract Brand Name (field 6)
            brand_pattern = r'6\.\s*BRAND NAME.*?<div class="data">([^<]+)</div>'
            brand_match = re.search(brand_pattern, html, re.DOTALL | re.IGNORECASE)
            if brand_match:
                metadata['brand_name'] = html_module.unescape(brand_match.group(1).strip())
            
            # Extract Fanciful Name (field 7)
            fanciful_pattern = r'7\.\s*FANCIFUL NAME.*?<div class="data">([^<]+)</div>'
            fanciful_match = re.search(fanciful_pattern, html, re.DOTALL | re.IGNORECASE)
            if fanciful_match:
                metadata['fanciful_name'] = html_module.unescape(fanciful_match.group(1).strip())
            
            # Extract Issue Date (various possible patterns)
            issue_date_patterns = [
                r'Issue Date.*?<div class="data">([^<]+)</div>',
                r'Approval Date.*?<div class="data">([^<]+)</div>',
                r'Date Issued.*?<div class="data">([^<]+)</div>'
            ]
            for pattern in issue_date_patterns:
                date_match = re.search(pattern, html, re.DOTALL | re.IGNORECASE)
                if date_match:
                    metadata['issue_date'] = html_module.unescape(date_match.group(1).strip())
                    break
            
            # Extract Origin Code (OR) and Product Class/Type (CT)
            # These appear as label-data pairs in the HTML
            label_sections = re.findall(r'<div class="label">([^<]+)</div>\s*<div class="data">([^<]+)</div>', html)
            for label, data in label_sections:
                label_clean = html_module.unescape(label.strip()).rstrip(':').strip()
                data_clean = html_module.unescape(data.strip())
                
                if label_clean == 'OR':
                    metadata['origin_code'] = data_clean
                elif label_clean == 'CT':
                    metadata['product_class_type'] = data_clean
            
            return images, metadata
    except (OSError, http.client.HTTPException) as e:
        print(f"  Error fetching TTB page for {ttbid}: {e}")
        return [], {}

def download_ttb_labels(ttbid, labels_dir, skip_existing=True):
    """Download every registry attachment, retaining successful partial work."""
    if not re.fullmatch(r"[0-9]+", ttbid):
        raise ValueError(f"Invalid TTB ID: {ttbid!r}")
    ttbid_dir = labels_dir / ttbid
    try:
        state = load_state(ttbid_dir)
    except ValueError as error:
        print(f"{ttbid}: {error}; rebuilding label state")
        state = {"version": 1, "download": {}, "ocr": {"status": "pending"}}
    previous = state["download"]
    previous_ocr = state["ocr"].get("status")
    if (skip_existing and previous and download_complete(state)
            and (ttbid_dir / "README.md").is_file()
            and all(valid_image(ttbid_dir, name) for name in previous["expected_images"])):
        print(f"Skipping download for {ttbid} - already complete")
        return "skipped"

    print(f"Processing {ttbid}...")
    ttbid_dir.mkdir(parents=True, exist_ok=True)
    images, metadata = extract_label_images_and_metadata(ttbid)
    if not images or images == "CAPTCHA_DETECTED":
        state["download"] = {
            "expected_images": [], "downloaded_images": [], **previous, "status": "failed",
        }
        state["ocr"] = {"status": "pending"}
        save_state(ttbid_dir, state)
        if images == "CAPTCHA_DETECTED":
            return "captcha"
        print(f"  No label images found for {ttbid}")
        return "failed"

    attachments = {}
    for idx, filename in enumerate(images, 1):
        upper = filename.upper()
        if 'FL' in upper or 'FRONT' in upper or 'FRT' in upper:
            output_name = 'front_label.jpg'
        elif 'BL' in upper or 'BACK' in upper:
            output_name = 'back_label.jpg'
        else:
            output_name = f'label_{idx}.jpg'
        if output_name in attachments:
            output_name = f'label_{idx}.jpg'
        attachments[output_name] = filename

    expected = list(attachments)
    downloaded = []
    fetched = []
    state["download"] = {
        "status": "pending",
        "expected_images": expected,
        "downloaded_images": downloaded,
        "attachments": attachments,
    }
    state["ocr"] = {"status": "pending"}
    save_state(ttbid_dir, state)
    reusable = previous.get("attachments", {}) if skip_existing else {}
    # Legacy folders have no attachment mapping; output names are derived from
    # the registry inventory, so reuse a present legacy image with the same name.
    legacy = skip_existing and "attachments" not in previous
    for name, filename in attachments.items():
        if ((reusable.get(name) == filename or legacy)
                and name in previous.get("downloaded_images", [])
                and valid_image(ttbid_dir, name)):
            downloaded.append(name)
            continue
        params = urllib.parse.urlencode({"filename": filename, "filetype": "l"})
        print(f"  Downloading {name}...")
        if download_file(f"{ATTACHMENT_URL}?{params}", ttbid_dir / name):
            downloaded.append(name)
            fetched.append(name)
        else:
            print(f"  Failed to download {name}")
        save_state(ttbid_dir, state)
        time.sleep(0.5)

    complete = len(downloaded) == len(expected)
    state["download"]["status"] = "complete" if complete else "failed"
    readme = ttbid_dir / "README.md"
    if downloaded and (fetched or not readme.is_file()):
        write_readme(ttbid_dir, ttbid, metadata, downloaded)
    elif (complete and (legacy or previous_ocr == "complete")
          and OCR_HEADER in readme.read_text(encoding="utf-8", errors="replace")):
        # Nothing new was downloaded, so keep the existing README and extracted text.
        state["ocr"] = {"status": "complete"}
    save_state(ttbid_dir, state)
    return "success" if complete else "failed"


def write_readme(ttbid_dir, ttbid, metadata, downloaded):
    """Describe only the attachments successfully downloaded for this label."""
    readme_path = ttbid_dir / 'README.md'
    with open(readme_path, 'w', encoding="utf-8") as f:
        f.write(f"# TTB COLA Label Images - TTBID {ttbid}\n\n")
        
        # Add metadata if available
        if metadata.get('brand_name'):
            f.write(f"**Brand Name:** {metadata['brand_name']}\n\n")
        if metadata.get('fanciful_name'):
            f.write(f"**Fanciful Name:** {metadata['fanciful_name']}\n\n")
        if metadata.get('issue_date'):
            f.write(f"**Issue Date:** {metadata['issue_date']}\n\n")
        if metadata.get('origin_code'):
            f.write(f"**Origin Code:** {metadata['origin_code']}\n\n")
        if metadata.get('product_class_type'):
            f.write(f"**Product Class/Type:** {metadata['product_class_type']}\n\n")
        
        f.write(f"**Source:** [TTB Public COLA Registry](https://ttbonline.gov/colasonline/viewColaDetails.do?action=publicFormDisplay&ttbid={ttbid})\n\n")
        
        f.write(f"## Label Images\n\n")
        
        # Embed images with markdown syntax
        for img_name in sorted(downloaded):
            # Create a nice display name
            display_name = img_name.replace('_', ' ').replace('.jpg', '').title()
            f.write(f"### {display_name}\n\n")
            f.write(f"![{display_name}](./{img_name})\n\n")

def main():
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description='Download TTB COLA label images for all TTB IDs in whiskeyindex.csv'
    )
    parser.add_argument('--ttbid', type=str, help='Download labels for a specific TTB ID only')
    parser.add_argument('--limit', type=int, help='Only process first N TTB IDs (for testing)')
    parser.add_argument('--skip-existing', action='store_true', default=True,
                        help='Reuse verified downloads (default: True)')
    parser.add_argument('--no-skip-existing', action='store_false', dest='skip_existing',
                        help='Re-download all TTB IDs even if they exist')
    args = parser.parse_args()
    
    # Get repository root
    repo_root = Path(__file__).parent.parent.parent
    csv_file = repo_root / '_data' / 'whiskeyindex.csv'
    labels_dir = repo_root / 'labels'
    
    # Create labels directory
    labels_dir.mkdir(exist_ok=True)
    
    # Handle single TTB ID mode
    if args.ttbid:
        if not re.fullmatch(r"[0-9]+", args.ttbid):
            parser.error("--ttbid must contain only ASCII digits")
        ttbids = [args.ttbid]
        print(f"Processing single TTB ID: {args.ttbid}\n")
    else:
        # Get unique TTB IDs from CSV
        ttbids = get_unique_ttbids(csv_file)
        
        # Apply limit if specified
        if args.limit:
            ttbids = ttbids[:args.limit]
            print(f"Processing first {args.limit} TTB IDs (limited for testing)")
        
        print(f"Found {len(ttbids)} unique TTB IDs to process")
    
    print(f"Skip existing: {args.skip_existing}\n")
    
    # Process each TTB ID
    success = 0
    failed = 0
    skipped = 0
    captcha_detected = False
    
    for i, ttbid in enumerate(ttbids, 1):
        print(f"\n[{i}/{len(ttbids)}] ", end='')
        
        result = download_ttb_labels(ttbid, labels_dir, skip_existing=args.skip_existing)
        
        if result == 'success':
            success += 1
        elif result == 'skipped':
            skipped += 1
        elif result == 'captcha':
            # Captcha detected - stop processing immediately
            captcha_detected = True
            print(f"\n{'='*60}")
            print(f"❌ STOPPED: Captcha detected on TTB ID {ttbid}")
            print(f"{'='*60}")
            print(f"Processed {i-1} of {len(ttbids)} TTB IDs before blocking.")
            print(f"Please wait before running another batch.")
            print(f"{'='*60}\n")
            break
        else:
            failed += 1
        
        # Be nice to the server - delay between requests
        if i < len(ttbids):
            time.sleep(1)
    
    print(f"\n\n{'='*60}")
    print(f"Summary:")
    print(f"  Success: {success}")
    print(f"  Failed:  {failed}")
    print(f"  Skipped: {skipped}")
    if captcha_detected:
        print(f"  ⚠️  Captcha: BLOCKED (stopped processing)")
    print(f"  Total:   {len(ttbids)}")
    print(f"{'='*60}")
    
    return 0 if (failed == 0 and not captcha_detected) else 1

if __name__ == '__main__':
    sys.exit(main())
