"""Cross-check one reviewed public test receipt without moving video or publishing."""

from pathlib import Path
import json
from media_inbox import BASE, read, restriction, editorial, published_transcript_error


def main():
    receipt = json.loads(Path(__file__).with_name("media_acceptance.json").read_text())
    state = read(BASE / ".automation/fc_state.json")
    seeds = json.loads((BASE / "bilibili_seeds.json").read_text())["seeds"]
    if not state["published"] or not receipt["text"] or not receipt["version"]:
        raise ValueError("No valid input")
    url = receipt["url"]
    a, b = receipt["interval"]
    meta = dict(source_sha256=receipt["source_sha256"], segments=[dict(start=a, end=b)])
    checks = {
        "source": restriction(url, seeds),
        "version": editorial.source_version_error(meta, url, state),
        "overlap": editorial.source_reuse_error(meta, url, state),
        "transcript": published_transcript_error(
            [dict(text=receipt["text"])], [dict(start=0, end=0)], state
        ),
    }
    print(
        json.dumps(
            dict(
                public_run=receipt["run"],
                history_batches=len(state["published"]),
                clip_sha256=receipt["clip_sha256"],
                checks=checks,
                status="blocked" if any(checks.values()) else "review",
                publishable=False,
            ),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
