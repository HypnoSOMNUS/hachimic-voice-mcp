"""Optional helper: import HachiMic's 3 bundled reference styles into local voice library.

Reads ONLY from the user's own local HachiMic checkout (<HACHIMIC_DIR>/examples/references/).
Requires --consent-bundled-license confirming you reviewed HachiMic's presets/LICENSE.md.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import sys
import time

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import hachimic_backend as backend  # noqa: E402

BUNDLED_STYLES = (
    ("哈基米 · 平稳讲解", "平稳讲解.wav", "平稳讲解.txt"),
    ("哈基米 · 反转吐槽", "反转吐槽.wav", "反转吐槽.txt"),
    ("哈基米 · 晚安收尾", "晚安收尾.wav", "晚安收尾.txt"),
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import HachiMic's 3 official bundled reference styles into your local HachiMic voice library."
    )
    parser.add_argument("--hachimic-dir", type=Path, required=True, help="Path to your local HachiMic checkout")
    parser.add_argument("--port", type=int, default=backend.DEFAULT_PORT, help="Local HachiMic port (default 8794)")
    parser.add_argument(
        "--consent-bundled-license",
        action="store_true",
        help="Confirm you have read and agree to HachiMic's presets/LICENSE.md",
    )
    args = parser.parse_args()

    if not args.consent_bundled_license:
        print(
            "Please review <HACHIMIC_DIR>/presets/LICENSE.md first, then re-run with --consent-bundled-license.",
            file=sys.stderr,
        )
        return 2

    ref_dir = args.hachimic_dir.expanduser().resolve() / "examples" / "references"
    if not ref_dir.is_dir():
        print(f"Reference directory not found: {ref_dir}", file=sys.stderr)
        return 1

    if not backend.is_service_up(port=args.port, timeout=0.5):
        print(f"HachiMic is not listening on 127.0.0.1:{args.port}. Please start HachiMic first.", file=sys.stderr)
        return 1

    status = backend.get_status(port=args.port, timeout=5.0)
    existing = {v.get("name"): v.get("id") for v in status.get("voices", []) if isinstance(v, dict)}

    for display_name, wav_name, txt_name in BUNDLED_STYLES:
        if display_name in existing:
            print(f"[SKIP] {display_name} already exists (id={existing[display_name]})")
            continue
        wav_path = ref_dir / wav_name
        txt_path = ref_dir / txt_name
        if not wav_path.is_file() or not txt_path.is_file():
            print(f"[MISS] Missing {wav_path} or {txt_path}", file=sys.stderr)
            continue
        transcript = txt_path.read_text(encoding="utf-8-sig").strip()
        draft = backend.api_json(
            "draft",
            {"wav": base64.b64encode(wav_path.read_bytes()).decode("ascii"), "consent": True},
            port=args.port,
            timeout=60.0,
        )
        did = draft["id"]
        try:
            job = backend.api_json(
                "render",
                {"voice": did, "text": "试听确认。", "transcript": transcript, "temporary": True, "seed": 13},
                port=args.port,
                timeout=30.0,
            )
            while True:
                st = backend.api_json("job", {"id": job["id"]}, port=args.port, timeout=15.0)
                if st["state"] == "done":
                    break
                if st["state"] in ("failed", "cancelled"):
                    raise RuntimeError(st.get("error") or st["state"])
                time.sleep(0.2)
            saved = backend.api_json(
                "save",
                {"id": did, "name": display_name, "transcript": transcript, "consent": True},
                port=args.port,
                timeout=30.0,
            )
            print(f"[OK] Imported {display_name} -> {saved['id']}")
        except Exception:
            try:
                backend.api_json("remove", {"id": did}, port=args.port, timeout=5.0)
            except Exception:
                pass
            raise

    final_voices = backend.get_status(port=args.port, timeout=5.0).get("voices", [])
    print("Available voices:", json.dumps(final_voices, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
