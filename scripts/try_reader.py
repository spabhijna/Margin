"""Run the Reader on a real photo and print the Transcription JSON.

    uv run python scripts/try_reader.py attempt.jpg --question-text "Expand (x+3)^2"
    uv run python scripts/try_reader.py attempt.jpg --question-image q.jpg
"""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from margin import images  # noqa: E402
from margin.reader import transcribe  # noqa: E402


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("attempt")
    p.add_argument("--question-image")
    p.add_argument("--question-text")
    args = p.parse_args()
    if not args.question_image and not args.question_text:
        p.error("give --question-image or --question-text")

    attempt = images.preprocess(Path(args.attempt).read_bytes())
    question = images.preprocess(Path(args.question_image).read_bytes()) if args.question_image else None
    t = await transcribe(attempt, question, args.question_text)
    print(t.model_dump_json(indent=2))


asyncio.run(main())
