"""Separately trained per-vendor serial number classification models.

Each supported vendor (Dell, Lenovo, HP, Acer, Apple) owns an independent
positive training corpus and its own statistical feature model trained via
Laplace-smoothed log-likelihoods + vendor structural validity constraints.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.models import SUPPORTED_BRANDS, UNKNOWN_BRAND

_SEQUENTIAL_RUNS = (
    "0123456789",
    "1234567890",
    "9876543210",
    "ABCDEFGHIJ",
    "ZYXWVUTSRQ",
)

# Feature importance weights for the per-vendor Naive Bayes scorer.
_FEATURE_WEIGHTS: Dict[str, float] = {
    "len": 3.0,
    "p1": 0.6,
    "p2": 1.6,
    "p3": 2.8,
    "l_bucket": 0.9,
    "d_bucket": 0.9,
    "has_io": 1.8,
    "head3_shape": 1.1,
    "hp_yww": 2.4,
    "tail_alpha": 0.8,
    "seq_dummy": 2.5,
}


def _char_mask(text: str) -> str:
    return "".join("D" if ch.isdigit() else "L" for ch in text)


def _has_sequential_dummy(serial: str) -> bool:
    for seq in _SEQUENTIAL_RUNS:
        for i in range(len(seq) - 5):
            if seq[i : i + 6] in serial:
                return True
    return False


def _is_hp_yww_structure(serial: str) -> bool:
    """Return True if 10-char serial carries HP's [Site:3][Year:1][Week:2][Seq:4] signature."""
    if len(serial) != 10:
        return False
    if not (serial[3].isdigit() and serial[4:6].isdigit()):
        return False
    week = int(serial[4:6])
    return 0 <= week <= 53


def extract_serial_features(serial: str) -> Dict[str, float]:
    """Extract weighted structural, positional, and prefix features from a serial."""
    s = (serial or "").strip().upper()
    length = len(s)
    letter_count = sum(1 for ch in s if ch.isalpha())
    digit_count = length - letter_count
    has_io = 1 if ("I" in s or "O" in s) else 0
    hp_yww = 1 if _is_hp_yww_structure(s) else 0
    tail_alpha = 1 if (length >= 7 and any(ch.isalpha() for ch in s[6:])) else 0
    seq_dummy = 1 if _has_sequential_dummy(s) else 0

    features: Dict[str, float] = {
        f"len:{length}": _FEATURE_WEIGHTS["len"],
        f"l_bucket:{min(letter_count, 6)}": _FEATURE_WEIGHTS["l_bucket"],
        f"d_bucket:{min(digit_count, 6)}": _FEATURE_WEIGHTS["d_bucket"],
        f"has_io:{has_io}": _FEATURE_WEIGHTS["has_io"],
        f"hp_yww:{hp_yww}": _FEATURE_WEIGHTS["hp_yww"],
        f"tail_alpha:{tail_alpha}": _FEATURE_WEIGHTS["tail_alpha"],
        f"seq_dummy:{seq_dummy}": _FEATURE_WEIGHTS["seq_dummy"],
    }
    if length >= 1:
        features[f"p1:{s[0]}"] = _FEATURE_WEIGHTS["p1"]
    if length >= 2:
        features[f"p2:{s[:2]}"] = _FEATURE_WEIGHTS["p2"]
    if length >= 3:
        features[f"p3:{s[:3]}"] = _FEATURE_WEIGHTS["p3"]
        features[f"head3_shape:{_char_mask(s[:3])}"] = _FEATURE_WEIGHTS["head3_shape"]
    return features


@dataclass
class VendorSerialModel:
    """One vendor's independently trained generative feature model."""

    brand: str
    feature_counts: Dict[str, float] = field(default_factory=dict)
    total_weight: float = 0.0
    sample_count: int = 0
    vocab_size: int = 1
    gate_fn: Optional[Callable[[str], bool]] = None

    @classmethod
    def train(
        cls,
        brand: str,
        samples: Sequence[str],
        gate_fn: Optional[Callable[[str], bool]] = None,
    ) -> "VendorSerialModel":
        """Train this vendor's model independently on its own positive serial corpus."""
        counts: Dict[str, float] = {}
        total = 0.0
        n_samples = 0
        for raw in samples:
            s = (raw or "").strip().upper()
            if not s or not s.isascii() or not s.isalnum():
                continue
            n_samples += 1
            feats = extract_serial_features(s)
            for feat, weight in feats.items():
                counts[feat] = counts.get(feat, 0.0) + weight
                total += weight

        return cls(
            brand=brand,
            feature_counts=counts,
            total_weight=total,
            sample_count=n_samples,
            vocab_size=max(1, len(counts)),
            gate_fn=gate_fn,
        )

    def score(self, serial: str, smoothing: float = 0.5) -> float:
        """Compute normalized log-likelihood score for ``serial`` under this vendor model."""
        if self.gate_fn is not None and not self.gate_fn(serial):
            return -math.inf
        if self.sample_count == 0:
            return -math.inf

        feats = extract_serial_features(serial)
        denom = self.total_weight + smoothing * (self.vocab_size + len(feats))
        log_prob = 0.0
        total_w = 0.0
        for feat, weight in feats.items():
            cnt = self.feature_counts.get(feat, 0.0)
            prob = (cnt + smoothing) / denom
            log_prob += weight * math.log(prob)
            total_w += weight
        return log_prob / max(1.0, total_w)


# ---------------------------------------------------------------------------
# Per-vendor positive training corpora (built from vendor serial grammars)
# ---------------------------------------------------------------------------

def _build_hp_training_corpus(hp_prefixes_3: Iterable[str]) -> List[str]:
    """Generate representative HP 10-char training examples per plant prefix."""
    samples: List[str] = []
    # Mix real-style YWW (year + week) + mixed alphanumeric/numeric suffixes across all HP prefixes
    patterns = (
        ("3", "31", "0617"),
        ("3", "38", "0D44"),
        ("2", "46", "08N2"),
        ("4", "22", "BH43"),
        ("7", "29", "WJ7T"),
        ("1", "23", "4567"),
        ("4", "45", "5667"),
        ("9", "87", "6543"),
        ("0", "00", "0000"),
        ("8", "14", "1A2B"),
    )
    for prefix in sorted(hp_prefixes_3):
        p = prefix.upper()
        for yr, wk, tail in patterns:
            samples.append(f"{p}{yr}{wk}{tail}")
    return samples


def _build_lenovo_training_corpus(lenovo_prefixes: Iterable[str]) -> List[str]:
    samples: List[str] = []
    tails = ("050BBP", "2999DM", "1A2B3C", "998877", "0MNVU1", "4K91ZT")
    for prefix in sorted(lenovo_prefixes):
        p = prefix.upper()
        for tail in tails:
            samples.append(f"{p}{tail}")
    return samples


def _build_acer_training_corpus(acer_prefixes: Iterable[str]) -> List[str]:
    samples: List[str] = []
    tails = (
        "EF2SI001123456789012",
        "30HSI040520016020700",
        "30HSI0DZ6080C9A10700",
        "ABC123456789012345",
        "G12SI005412009812300",
    )
    for prefix in sorted(acer_prefixes):
        p = prefix.upper()
        for tail in tails:
            samples.append(f"{p}{tail}")
    return samples


def _build_dell_training_corpus() -> List[str]:
    return [
        "8X4K2P1",
        "H123456",
        "16RJZL2",
        "BSTZ623",
        "8STZ623",
        "2W7KX52",
        "16PKZL2",
        "7STZ623",
        "1STZ623",
        "5STZ623",
        "B170YC2",
        "9STZ623",
        "0000000",
        "ZZZZZZZ",
        "G9K3M42",
        "D4R8T12",
        "J7N2P53",
        "F3Q9V11",
    ]


def _build_apple_training_corpus() -> List[str]:
    return [
        # 12-char Mac / iPad / iPhone generation
        "C02CG123MD6R",
        "C02ZN41JLVDL",
        "C07F81A2Q6L4",
        "FVFZ9123L414",
        "FVH23456Q6L7",
        "DLX81234H5X9",
        "DMP74123Q1GC",
        "DN6W9123N734",
        "F17X8234N72R",
        "F2LY4123N73K",
        "G8V32145P71M",
        "H0J43218Q6N5",
        "YM0123456ABC",
        # 11-char legacy Apple generation
        "W8840123456",
        "W8012345ABC",
        "YM924123X9L",
        # 10-char randomized Apple serials (high letter ratio, no I/O, non-YWW)
        "K4T2P9X7L1",
        "H9X3M2Q8W4",
        "F7L4K9N2P6",
        "J6R8V3T5M9",
        "Q3W7N5K8Y2",
        "D2M9P4R7X5",
        "G5Y8L3W2T6",
        "C8N4H6K2M7",
    ]


class MultiVendorSerialClassifier:
    """Routes a serial across independently trained per-vendor models."""

    def __init__(self, models: Mapping[str, VendorSerialModel]) -> None:
        self.models: Dict[str, VendorSerialModel] = dict(models)

    def score_all(self, serial: str) -> Dict[str, float]:
        s = (serial or "").strip().upper()
        if not s or not s.isascii() or not s.isalnum():
            return {brand: -math.inf for brand in SUPPORTED_BRANDS}
        return {
            brand: self.models[brand].score(s)
            for brand in SUPPORTED_BRANDS
            if brand in self.models
        }

    def predict(
        self,
        serial: str,
        min_margin: float = 0.05,
    ) -> Tuple[str, Dict[str, float]]:
        """Predict canonical brand or UNKNOWN if no vendor model passes confidently."""
        s = (serial or "").strip().upper()
        scores = self.score_all(s)
        valid_candidates = [
            (brand, sc)
            for brand, sc in scores.items()
            if not math.isinf(sc)
        ]
        if not valid_candidates:
            return UNKNOWN_BRAND, scores

        valid_candidates.sort(key=lambda item: item[1], reverse=True)
        best_brand, best_score = valid_candidates[0]
        if len(valid_candidates) >= 2:
            runner_up_score = valid_candidates[1][1]
            if (best_score - runner_up_score) < min_margin:
                return UNKNOWN_BRAND, scores

        return best_brand, scores


def build_default_classifier(
    acer_prefixes: Iterable[str],
    lenovo_prefixes: Iterable[str],
    hp_prefixes_3: Iterable[str],
    apple_excluded_10_prefixes: Iterable[str],
    dell_reserved_words: Iterable[str],
) -> MultiVendorSerialClassifier:
    """Train all 5 vendor models separately and assemble the multi-vendor classifier."""
    acer_set = {p.upper() for p in acer_prefixes}
    lenovo_set = {p.upper() for p in lenovo_prefixes}
    hp_set = {p.upper() for p in hp_prefixes_3}
    apple_excl_set = {p.upper() for p in apple_excluded_10_prefixes} | lenovo_set
    hp_prefix2_set = {p[:2] for p in hp_set}
    dell_reserved = {w.upper() for w in dell_reserved_words}

    def _acer_gate(s: str) -> bool:
        return 20 <= len(s) <= 25 and s[:2] in acer_set

    def _dell_gate(s: str) -> bool:
        return len(s) == 7 and s not in dell_reserved

    def _lenovo_gate(s: str) -> bool:
        return len(s) == 8 and s[:2] in lenovo_set

    def _hp_gate(s: str) -> bool:
        if len(s) != 10:
            return False
        if s[:3] in hp_set:
            return True
        # Generalized HP site-year-week structure for unseen factory codes:
        # requires CCYWWSSSSS with week 01..53, at least one letter in prefix,
        # not starting with 1S (Lenovo MTM), and not sequential dummy digits.
        if (
            _is_hp_yww_structure(s)
            and 1 <= int(s[4:6]) <= 53
            and any(ch.isalpha() for ch in s[:3])
            and not s.startswith("1S")
            and not _has_sequential_dummy(s)
            and any(ch.isalpha() for ch in s[6:])
        ):
            return True
        return False

    def _apple_gate(s: str) -> bool:
        length = len(s)
        if length not in (10, 11, 12):
            return False
        if "I" in s or "O" in s:
            return False
        if s.startswith("1S"):
            return False
        if _has_sequential_dummy(s):
            return False

        letter_count = sum(1 for ch in s if ch.isalpha())
        digit_count = length - letter_count
        if digit_count < 2:
            return False

        if length == 10:
            if s[:3] in hp_set or s[:2] in apple_excl_set or s[:2] in hp_prefix2_set:
                return False
            # Reject HP-shaped 10-char serials (CCYWWSSSSS or low letter counts <= 3)
            if _is_hp_yww_structure(s) and letter_count <= 4:
                return False
            if letter_count < 4:
                return False
        else:
            if letter_count < 2:
                return False
        return True

    models = {
        "Acer": VendorSerialModel.train(
            "Acer", _build_acer_training_corpus(acer_set), gate_fn=_acer_gate
        ),
        "Dell": VendorSerialModel.train(
            "Dell", _build_dell_training_corpus(), gate_fn=_dell_gate
        ),
        "Lenovo": VendorSerialModel.train(
            "Lenovo", _build_lenovo_training_corpus(lenovo_set), gate_fn=_lenovo_gate
        ),
        "HP": VendorSerialModel.train(
            "HP", _build_hp_training_corpus(hp_set), gate_fn=_hp_gate
        ),
        "Apple": VendorSerialModel.train(
            "Apple", _build_apple_training_corpus(), gate_fn=_apple_gate
        ),
    }
    return MultiVendorSerialClassifier(models)
