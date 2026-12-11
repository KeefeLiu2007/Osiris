"""
An example add-on: flip a coin or roll a dice.

HOW ADD-ONS WORK
Every .py file in this folder is loaded when Osiris starts. Osiris calls its
handle() function with what you said. If the add-on wants to answer, it
returns the sentence to say out loud. If not, it returns None and Osiris
carries on as normal.

Copy this file, rename it, and change it to make your own skill.
(Files starting with _ are ignored, so _my_draft.py won't load.)
"""

import random


def handle(text):
    """text is what you said, for example "flip a coin"."""
    text = text.lower()

    if "flip a coin" in text or "toss a coin" in text:
        return random.choice(["Heads!", "Tails!"])

    if "roll a dice" in text or "roll a die" in text:
        return f"You rolled a {random.randint(1, 6)}."

    return None  # not for me, let Osiris handle it
