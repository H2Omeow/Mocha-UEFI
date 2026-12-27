#!/usr/bin/python3 -B
"""writer.py for --demo of 刷系统.py: the same work, on a plain file instead of a card.  fake_writer.py FILE (the arguments of writer.py)"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_card

writer = fake_card.writer
file = sys.argv.pop(1)
writer.Card = lambda name, diskseq, size: fake_card.FakeCard(file)
writer.os.geteuid = lambda: 0
writer.main()
