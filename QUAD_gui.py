#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DIAMO Backtest - QUAD-ASYMMETRIC-GOLD-SRV panel.
Needs quad_backtest.py in the same folder. That file is NOT modified at run time:
the Settings tab only changes values in memory for the run.

Start it with QUAD.bat (double-click), or drop a candle file on QUAD.bat.
Type your starting capital in the "Capital $" box and press Run: the panel shows the final balance
at the end of the chosen period (the robot sizes every lot from the balance, so the result depends on the capital).
"""

import os
import re
import sys
import datetime
import base64
import zlib
import time
import queue
import threading
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    import quad_backtest as qb
    qb.DEFAULTS, qb.prepare, qb.run
except Exception as _e:
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("DIAMO", "Could not load quad_backtest.py (it must be in the same folder as "
                                  "QUAD_gui.py).\n\n%s" % _e)
    sys.exit(1)

ROBOT = "QUAD-ASYMMETRIC-GOLD-SRV"
DEFAULTS = dict(qb.DEFAULTS)


# ---------------------------------------------------------------------
#          green / red for + / - numbers, and the colour table
# ---------------------------------------------------------------------

COL = {"pos": "#1e8449", "neg": "#c0392b", "zero": "#7f8c8d", "plain": "#222222", None: "#222222"}
_SIGNED = re.compile(r"(?<![\w.])([+-]\d+(?:\.\d+)?[R$]?)")


def colorize(text, force=None):
    """split a text into [(piece, kind)]; kind = pos / neg / zero for signed numbers, else None"""
    text = str(text)
    if force:
        return [(text, force)]
    out = []
    for i, part in enumerate(_SIGNED.split(text)):
        if not part:
            continue
        if i % 2:
            v = float(re.match(r"[+-]\d+(?:\.\d+)?", part).group())
            out.append((part, "pos" if v > 0 else "neg" if v < 0 else "zero"))
        else:
            out.append((part, None))
    return out


def stat_cells(r):
    """stats row (metric, value[, forced colour]) -> two cells"""
    return [(r[0], "plain"), (r[1], r[2] if len(r) > 2 else None)]


class ColorTable(ttk.Frame):
    """small read-only table where every number gets its own colour (Treeview cannot do that)"""

    def __init__(self, parent, cols, weights, aligns):
        super().__init__(parent)
        self.cols, self.weights, self.aligns = cols, weights, aligns
        self.cv = tk.Canvas(self, highlightthickness=0, background="#ffffff")
        vs = ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=vs.set)
        self.cv.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.body = tk.Frame(self.cv, background="#ffffff")
        self.win = self.cv.create_window((0, 0), window=self.body, anchor="nw")
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(self.win, width=e.width))
        self.body.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.bind_all("<MouseWheel>", self._wheel, add="+")
        self.set_rows([])

    def _wheel(self, e):
        if self.winfo_ismapped():                      # only the visible table scrolls
            self.cv.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units")

    def _cell(self, row, ci, content, bg, bold, default_fg):
        text, force = content if isinstance(content, tuple) else (content, None)
        fr = tk.Frame(self.body, background=bg)
        fr.grid(row=row, column=ci, sticky="nsew")
        inner = tk.Frame(fr, background=bg)
        inner.pack(anchor=self.aligns[ci], padx=8, pady=3)
        for piece, kind in colorize(text, force):
            signed = kind in ("pos", "neg", "zero")
            fg = COL[kind] if kind else default_fg
            tk.Label(inner, text=piece, foreground=fg, background=bg, borderwidth=0, padx=0, pady=0,
                     font=("Segoe UI", 9, "bold" if (bold or signed) else "normal")).pack(side="left")

    def set_rows(self, rows):
        """rows = [(cells, kind)] ; kind = None / 'total' / 'key'"""
        for w in self.body.winfo_children():
            w.destroy()
        for ci, w in enumerate(self.weights):
            self.body.columnconfigure(ci, weight=w)
        for ci, h in enumerate(self.cols):
            self._cell(0, ci, (h, "plain"), "#e8ecf1", True, "#222222")
        sep = tk.Frame(self.body, height=1, background="#c9d0d8")
        sep.grid(row=1, column=0, columnspan=len(self.cols), sticky="ew")
        r = 2
        for n, (cells, kind) in enumerate(rows):
            bg = "#eef2f7" if kind == "total" else "#fdf0ee" if kind == "key" else ("#ffffff", "#f7f9fc")[n % 2]
            fg = "#922b21" if kind == "key" else "#222222"
            for ci, c in enumerate(cells):
                self._cell(r, ci, c, bg, kind in ("total", "key"), fg)
            tk.Frame(self.body, height=1, background="#e3e7ec").grid(
                row=r + 1, column=0, columnspan=len(self.cols), sticky="ew")
            r += 2


# ---------------------------------------------------------------------
#              PDF report (no extra library needed)
# ---------------------------------------------------------------------

_HV = ([278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278] + [556] * 10 +
       [278, 278, 584, 584, 584, 556, 1015] +
       [667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611] +
       [278, 278, 278, 469, 556, 333] +
       [556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500] +
       [334, 260, 334, 584])
_HB = ([278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278] + [556] * 10 +
       [333, 333, 584, 584, 584, 611, 975] +
       [722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611] +
       [333, 278, 333, 584, 556, 333] +
       [556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500] +
       [389, 280, 389, 584])


def tw(s, size, bold=False):
    tab = _HB if bold else _HV
    return sum(tab[ord(c) - 32] if 32 <= ord(c) < 127 else 556 for c in str(s)) * size / 1000.0


ICON_W, ICON_H = 160, 157
ICON_RGB = (
    "eNpkmwVUG9n7v1PB3QKEEJzghAT3BCchBEJc0AR3d62XGnWl3q1v1+q+Upfttrt1d2hpoUgyM/87k3b3+zv/nue8vZkMbXoePve+"
    "9w7VMrTUMrQCaBvhdYytdIwtdY0t9Yyt9E0AlgamloamVsZmeBNzvKkF3twSb2llbWVljcdbg1+2NjZ2tjb2BBsHoo0LieDpbO/t"
    "au/uYO2EN3aw1CPbGYd622cmBBfJ2Z11+YtnVa9d1j24Zvam1d0bV3dvWN21fmXH+pWd61d1bVzTs2F174bVPWC8flXPulVd61Z2"
    "AtauBIOudau6163qXLeiDbAWsLxl7YpW9OWqDvQ6+m732lVda1eC2rNuNaAXvYJ+ec+aFe1rlretXdmxdlXnmhWdq5e3r1vZsWFN"
    "36Z1czaunb1hzZxN6+dv2bho++bFWwf7N2+cv2n9nI3rZm/eMHfLhjmD6+ds3jAP3Dm4Yf7mjQu2burfumnh1k0Ltm5csEXzcrB/"
    "2ybAoq2bFm0bXLJ9y9Jd25ajbF2+c+vAji3gymLwJ28b7N+yCbBw0wbwVYsHV/cunVfT3VhQms/PYkbFhXiF+jgEe5HC/JwZwd6p"
    "UdR0Oi0rjiaID8yKD8qKD+bFBclSghvEUeLEoORIanwEjR5GjQ4JiAiihFD9Q6h+/r4+ru5ejq6edo5kG5I73t7N0s7NzM7NlOBm"
    "YuuqZWipbWSpZYRWHSMrPcwvKtfU0sAElWtkZmVibmUG5FrgLVCzNsCsjY01wRZPtLUm2Vm7kggezvYu9nhHvJEH0SQ2kFyZz9uw"
    "tOv80e0Pb/30+fUZ9adzyJfzyORZlPETyPgRZOxnZOxHZPQHZPRHdDx+GBk/hkwcQ8aPou9++QkZA299j3w+iHw+gNZP+5GR3Sgf"
    "v0M+7EQ+7ED5uAMb7/zvytB2ZHgHxnbkPWAb8m4Qeb0Reb0BebUWebEGebEKebkCq6uRl2uQl+uRl5swNiAv1yEvNPes/srr9cjb"
    "QfRPAH/s0Dbsj92FDO9EGdqFMgw+zG6Uj3uRj/uRjwcwDqL1w37kwz7kw16MPegYvXgAu7gL+1fsh4aPjL4+9fzvE5fO7N2/ecns"
    "RkVOBp0ZRmaFuWenBtUIYxol9FpRbCU/ukkas6wyqYoXKUkK4SWEZMaFpNODUqMDEyKokUH+/j4+7mRvJzdPeycywcHdmuRuRXQz"
    "I6CYElC/GsWYX5BcSz0T1PJXuaZWJmZWpuZ44NfCEm+Ft8ZjsSUSbIBZkFlXBwIRb2ZvbhBDJXfWFJ78cde7538h0GsEuYtM/oZ8"
    "+hF+/5369TbV623q19vVb3ao32xXo+Mt6peDGJvVrzajLzW82qx6Nah6tVH9cr36+Vr18zXq56tRnq1UP12hejKgerJMjaF6slT9"
    "ZIn6yWLV48WqR4BFqkf9qocLVQ8WqB4uUD+Yr7o/T3V3turvvqnb3RO32ib/bJm42TIB6p+tk7cw/myd+LNt4mbrxM22iT/bwXgc"
    "pRXcPPFX++RfHZO3O6b+7lT93a2626u616e6P1v1YK7qPsYDDfM0qB9qmK96NF8F6sMF6Cf5yiLVwyWqR8tUjwZUD5eqHvSr7i+Y"
    "ug9uWAQ9Xo68HESGDyHjvyHQ34j62ejQ39d//X7TwvrOguSe7LB11UmDjZyVNayNjczTS3kDFUkNYqA7ppgbXZAeIWeFsemBEYH+"
    "FD8fT080wg4uHkRHsq2DO57kbkl0N0cj7K6Rq2NopWsE0ITXEpuZ0eRiMzMaXktLNLkgugRba3uCtbO9rZujnR3exBFvIE6L3r9l"
    "YOjFdQR6iEzdQD6dg4aPqYaOqIYOq4d+hoYPwR8OIZ++R0YPIaMgmL8gX44iX44hY8fQ+gWk9RdkDAvs2CHsnu+xzO5HPu1FRvYg"
    "HzXsRr/t0QSBHG1F44kGahsyBMZbkKEt6MUhbDAEErcRebseebMWeb0aebUSeTmAPF+MPOvHWISNFyNPQV2CDkB9il3RAN59vgR5"
    "sRR5CViGvBpA3ixH3qxC3q5B3q1D3m9E3m9C3m9G3m9B/16UQeziBuT9euT9OuTdWuTdGqyuwy6Cm8EHw4KPRn4H+gnfD2JsQd7u"
    "gN98B73erXq1d+r1HtXbPcjwT8jEBQS6OzZ059a5734drLiwRnxuuej31aI3P5edWJS1vp7ZX57Sq0hoy4kvzIxKiw2MDqYEAsHe"
    "PmSyl7Orp70z2Q5VTLayJ1ugioFfCyy8/668qFxNco2x5H5bc9EVl2CDxhaYJdlakaz0c7Nizx3ZDU88R5B7yMeTqnf71e/2Qe8P"
    "wB8OI2PnkMmLyORl9eiZqff7Rh5tfnt75etrC19dmf/mysJ3V/vfX1s0dG3x+2v9767Of3d17rurc95dnfX26iwwGLo2e+j67OEb"
    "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"
    "/M/51eiT4pe7pj6cHr21KMYHjyMGGXkmZBR2FDfOcaKluIUwXYJSgFxH9McY0Meg9tQkYkDSN7MJtn4JNn6JGEnWfqhf7PxW45cJ"
    "9pLo1hLdbHLBVtQwUGwIulnQA0dX6DOa9JJ7DdIWarGX4ThrcVlbcPxdONFenPQQLudnXP5RnOIkrvAkTnkKpziBKziGUxzDFR5H"
    "KdJwDKc8giv4GZf7Ay77AE4GvnAPTrobJ96NE32HE+7E8bbhuJtw3I24jLU49mocexWONYBLXohL6MPFd+PiOnGx7Th6O47Rib5M"
    "6tNnzTZN6zNndlmktlultFklNVnH19owKm3pZcTYYscYhWt0LjlK5hMlDIjmBkenxdBTmYnxwtTooszIntyYVWVRO1sYezroe9vD"
    "DrRSf2z3O97rd3Y+5fLK4Ic7o4cOp0KXRcitHOTPPNVVgFJ9swy+pTFejzzpUj9d+urGyt/2z9nal9dfkrKglDW/LGNWcUZXYWab"
    "glsmzcwXZeUIeVKhQCxEFQO/Ekl2RU2Tt18g0YlMtjE+vyTx0rq0n7sCz/WH3TrRHujrGUOxent7j2rkd9XL7+DPZx+fbHWxNZ/p"
    "GGTinZhbN1+obCRREoFf58AU9AfMqEmoXEqinX8CwQ/7IVL050gTrH3ibXzjrX0T8D6JeN9EPHp4i57VW/gzLfxZ5hS2KSUdbC3B"
    "psOIJjQIlumH5YH1Tg/Mjcm9+hkDM7IGrSt/ieq/HDtwnT34l2Tfg8pjLzrOvZn1x7uFl4bmXx6afWmo98L77j+Gui4MdV8c6ro4"
    "1HN5aBa4fnWo7+pQ95X3XRffdl58033pTc8ltHZffNP5++vWX181n33RcvZp57mnc889mXXmSefZJy1nHzedeVB3+l7NqbvVJ/+p"
    "Pf533bE7Tcf/bj7xT8upux1n7nad/qf79N+9p+70nQTc7j52q/PIjY6fLrcd+qP14K/N+840f3eiefsvrVsOtqzf2bZyY9/SJQsW"
    "9i6Z0zS/MmN+jt88qd88ocd8ods8vtOcDGIPE9+eZNESb9qSaNLHMd9WQjy/kPL6ZxZyuwR52AzfrlLfKFbdKFJfK1BfyYauyZA7"
    "pcizuZPPNt86sWRXn3RlWdyy8tRFFezZJek1cnahiJMryJTzuBI+mKPFIiH4XVxWXksNjLSxc7I1M91aE/DHWtb3rf5HegMenW1N"
    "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"
    "0p0TXsmJGYz52iaN++bWi561DIaruE8L75Ky7HiTsv+VdjhPw3Eq9Sp1qgVXY2rJB2rOe3pqB1mmbz3To44uqaULaunsOjqmlu7z"
    "iYk90ApTm9lffYbZzTCrFUbXwZBXMPA59HsKfR+hPha+2Lm9/kLEv/ewfztEEH9R9z8sukP44tLd5yHCZ0LJbfGcfzS/U+hUm+O5"
    "dufz7R6X2uW/mo1XqaCb5qjfqcTbVOodKvMulXWPKn9CJa2ui537LnFJXdKS+tQVjelrP6ZvbM78pi1tQ3Ov80z2nM22LmoPVSBf"
    "7uUhMwhw1pKSoVgqxROTQi2X6hVib6UwQOMRruPFGVzSve2e7slqPp3feDTr/bHMxmMZDUfT6g+n1h1Krdkb++lC0eSeERn+kqww"
    "VUKAKtJbGRNgiI2MUCk1Li6CEZnK65sLV5RLlnfj39iC/Vs0qNBk4ftTy8sfmab9iyz5mWtMVib3SsjtzdNEeBC4MVa47kSxVvH0"
    "sa76WBd9nIsB84130ic46hMdDMn2xjQ7U4atd46NbydOQDEnpAx3Xrv4obgyzz16e/pHxvN+u/Yh5XmPcr9DOf5O2V6mOWcom1MU"
    "HKeVp81HP1ILPtCzsW0b6ap6ul8dXV5LFddQhTV0dg2dVE0HVdNx75mBf1PcmU3s2R9hVhNMb4Jpn2HCBwK37xPU9wn0eQy9HxLh"
    "tovrs1WYMu6/GHTPP6HiT3JcblnJAe7Ld0mn7nkfC1XeR2X3dPveO5yl2AdabI602p1ocznV6nG2XX6+3XjZHHDFHHyVCr1OxfxB"
    "5/3eHjz1ZeS0lzFz3sbOr0lYWJe4uDFx+cfkNU1p61vT13/uc4WJ6DvB3kUmUPnzLRYWSrUiqVoiVStkSrVcoVfKvFWeARphmJYf"
    "b+JFq2xOLY1qPZNfezCt4XBq/aGU2oPJtQeSa39OfrM7uvlCp4VV8cneon/5RvnpYiPCVCqti4vHyCz1jc2dl5dLl3XzuLGt69hh"
    "JQNJft7f8mpHy4vvmaY9i0YlW/imKJIqY7N68jSRFrJRfH2Uuz7aohiePsZNR+Sqi3XRxTrp4pz08U66eMzX3pBia0yzNWXaeOdy"
    "/QhfdnCZTXRf8O3VZ92x1a2M4n6b6hEjwZX5Hu3yO213ieaeodgnKc4JmnPEbHuw/Zsaav4nZmwDPbSe6l1Ld6thOlczOe+Y1LdM"
    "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"
    "QuSXpOEXyLrxVkHzr0jV5wM3nsv/L0qO1QiO1TKHapl9tczuWrIjQjbXMlAUvxNh3qLbP1dFmGU1ZE2U9P+NVHxOGm1Hg1/7wi7S"
    "Yi9pfYCe//wTnnjW928y8B88n2HRU2b4FmJvTZL7kkBfJvQKyR3PhscJwuPl+RMMhROtRZOcJZMDlVNT60/3FE4fMuPjO1fXPz7Y"
    "/PqWEoi2d78Ba4hwv2n4aG/Lx8e6HJrh7ZxKgKhapdGoEa5CqZUrdBKlQayyiNU2kcYh0rrBWH8DxlfF13r5ugSe1oMGvlTtxlHz"
    "7L4MumWA25dk9cOb8CAmsSlP6+d5y4WWNOA7sUPw0xnFg6s0QyrEWxa0GtC33cguOVdPzF7U0bKom/vtAb6xbbyEUaLD95YxOsr3"
    "mSt2/Y9smTOVk8TEWxd8ES5fbSOsqW2D4NczCgir5kshodIxuG74nH45vnwwJeFLiVRHRhzBvfOtjtLy8xDWoc33kua7yQvfIOWm"
    "YJDl7mBb7iJNvkkb/MOYKzXk11rRyVr+8QhzJEL2R5g9EebrWrKxlvmwlvkgwqzDbcW8NTXMB1Ey7A/SYDtptpM0A7KQKoNPPkja"
    "HUW4vf5g+v1NBp0nwy6SV64yb95nSoYTbyeSMoDJGMXkTmLyJ/EKJkkKJ2uKp1jKpjrLpyXWn+GrmO4tm7ls3ebonbfuftfwxuel"
    "dyCV2l7/ztf1gS/cPNrX8sEP7XeOMjf3E7lSg3/UaiUHV4lwJSqLSG2HUAuCwn6UzsMmNWV81Tytj6fzQ2BlwTOrXTylg9WnkIye"
    "JAvI9iGZfeCGgStkWf5GwJfvLRdY0wnPMLlT8uZZpYMr1aDfLQtb9e/bbkSX8OXj8+a3Ny3s6lrb3/dqaw9h1EL4wHif1+//Fiyj"
    "/L+I6WeAipdRWoUKnVBuObGqfudiO0RevpQ6Z9SvLp5cqaiEwUurkK9QQ4iQWLPJ9Cuk3wXMYzsdJ+2PknaHSJsDpPU+0mIXab4T"
    "ry12kpa7BW12so22Tf7+ivdilP2tVvgLbv1mj9Tipu89UXZrhPcp3a2/Ac9tYN+rYTZFyatnSJPdpPX3+NtePIC/ucOPHFzyMij3"
    "HHnlIhlxmcx+zMw5TlytmeQ+TOYokjeJ5E9li6aJS6arymYaKuc4q+cmNp5vLl8QbjXn2+83RG/OufV1+e1tVRhnY+KtvrO96tGh"
    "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"
)
ICON_ALPHA = (
    "eNrt3T1uwkAYhOHP3iacAXEHpJRGnIEiZ6GlR1whSJEoQ0XBQcBHQEJKbmDvfllDyC91GEXvU9CAxGjWNt1g9imUZnfV9Hn30vqf"
    "a192z9PqzqwMdlWR090v6htE+xKyXtznhMWVeDn1eBPzZ2JM6RbZUoqnr9+MT2F+xRs85Xeb6DcVm/zyNPgZMJ/tw8FT6wLa5IeH"
    "72dcFDbL3bmIHGTWZfpsr3z0GF1GzvJYfjRYBFvqlHepcGmhuNwaM7V4XcDZ+00SbOJNUsuXGp+cApZF/5iiy4np2O9+MoKtvHVB"
    "ra9yuGCj2CbFfKmNIwuh2GrW1xW4zY+WoWZ75waHZnPV+roC59arParmi173qkb2eLuHYDXVra8rcLrWvfy6C3C91+5v/+rK15+/"
    "Cp/u+YQBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA4J9S339R389R3x9S329S379S3w9T319T369T3/9T309U359U3++U3z9V34+V"
    "39+V3y9W33+W38+W3x+X32/X37+X//8A0f9feAOoNebe"
)


BAND = (0.015, 0.045, 0.105)                 # dark navy of the DIAMO logo
GOLD, SILVER, SKY = (0.93, 0.74, 0.25), (0.88, 0.90, 0.93), (0.38, 0.70, 1.00)
GOLD_D, SILVER_D, SKY_D = (0.80, 0.58, 0.10), (0.50, 0.55, 0.62), (0.10, 0.42, 0.85)
NAVY, WHITE = (0.09, 0.13, 0.20), (1, 1, 1)
PDF_COL = {"pos": (0.12, 0.52, 0.28), "neg": (0.75, 0.22, 0.17), "zero": (0.50, 0.55, 0.55),
           "plain": (0.13, 0.13, 0.13), None: (0.13, 0.13, 0.13)}


class Pdf:
    W, H = 595.28, 841.89                      # A4 portrait, points

    def __init__(self):
        self.pages, self.cur = [], None

    def new_page(self):
        self.cur = []
        self.pages.append(self.cur)

    @staticmethod
    def _c(c):
        return "%.3f %.3f %.3f" % c

    def rect(self, x, y, w, h, fill=None, stroke=None, lw=0.5):
        ops = []
        if fill:
            ops.append("%s rg" % self._c(fill))
        if stroke:
            ops.append("%s RG %.2f w" % (self._c(stroke), lw))
        ops.append("%.2f %.2f %.2f %.2f re %s" % (x, self.H - y - h, w, h,
                                                  "B" if fill and stroke else "f" if fill else "S"))
        self.cur.append(" ".join(ops))

    def line(self, x1, y1, x2, y2, color=(0.8, 0.8, 0.8), lw=0.5, dash=0):
        d = ("[%d %d] 0 d " % (dash, dash)) if dash else ""
        self.cur.append("%s RG %.2f w %s%.2f %.2f m %.2f %.2f l S%s" % (
            self._c(color), lw, d, x1, self.H - y1, x2, self.H - y2, " [] 0 d" if dash else ""))

    def poly(self, pts, color, lw=1.0):
        if len(pts) < 2:
            return
        s = "%s RG %.2f w 1 j 1 J %.2f %.2f m" % (self._c(color), lw, pts[0][0], self.H - pts[0][1])
        for x, y in pts[1:]:
            s += " %.2f %.2f l" % (x, self.H - y)
        self.cur.append(s + " S")

    def text(self, x, y, s, size=9, bold=False, color=(0.13, 0.13, 0.13)):
        s = str(s).replace("\r", " ").replace("\n", " ")
        s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        self.cur.append("BT %s rg /%s %.2f Tf %.2f %.2f Td (%s) Tj ET" % (
            self._c(color), "F2" if bold else "F1", size, x, self.H - y, s))

    def image(self, x, y, w, h):
        """the DIAMO diamond icon (embedded in this file)"""
        self.use_img = True
        self.cur.append("q %.2f 0 0 %.2f %.2f %.2f cm /Im1 Do Q" % (w, h, x, self.H - y - h))

    def save(self, path, title):
        n = len(self.pages)
        img = getattr(self, "use_img", False)
        res = "/Font << /F1 3 0 R /F2 4 0 R >>" + (" /XObject << /Im1 %d 0 R >>" % (6 + 2 * n) if img else "")
        objs = ["<< /Type /Catalog /Pages 2 0 R >>",
                "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join("%d 0 R" % (5 + 2 * i) for i in range(n)), n),
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
        for i, ops in enumerate(self.pages):
            objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources << %s >> "
                        "/Contents %d 0 R >>" % (self.W, self.H, res, 6 + 2 * i))
            objs.append(("stream", "\n".join(ops)))
        if img:
            objs.append(("raw", base64.b64decode("".join(ICON_ALPHA)),
                         "/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray "
                         "/BitsPerComponent 8 /Filter /FlateDecode" % (ICON_W, ICON_H)))
            objs.append(("raw", base64.b64decode("".join(ICON_RGB)),
                         "/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                         "/BitsPerComponent 8 /Filter /FlateDecode /SMask %d 0 R" % (ICON_W, ICON_H, 5 + 2 * n)))
        t = title.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        objs.append("<< /Title (%s) /Producer (DIAMO Backtest) >>" % t)
        out = bytearray(b"%PDF-1.4\n")
        offs = []
        for i, o in enumerate(objs, 1):
            offs.append(len(out))
            if isinstance(o, tuple):
                data = o[1] if o[0] == "raw" else o[1].encode("latin-1", "replace")
                extra = (o[2] + " ") if o[0] == "raw" else ""
                out += ("%d 0 obj\n<< %s/Length %d >>\nstream\n" % (i, extra, len(data))).encode("ascii") + data + \
                    b"\nendstream\nendobj\n"
            else:
                out += ("%d 0 obj\n%s\nendobj\n" % (i, o)).encode("latin-1", "replace")
        xr = len(out)
        out += ("xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)).encode("ascii")
        for o in offs:
            out += ("%010d 00000 n \n" % o).encode("ascii")
        out += ("trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objs) + 1, len(objs), xr)).encode("ascii")
        with open(path, "wb") as f:
            f.write(out)



# ---------------------------------------------------------------------
#                     tables (no window code here)
# ---------------------------------------------------------------------

def neg_usd(v):
    return ("-%.2f$" % v) if v > 0.004 else "0.00$"


def usd(v):
    return "%.2f$" % v


def is_key(name):
    return name.startswith("FINAL BALANCE") or name.startswith("MAX DRAWDOWN")


def stat_cells(r):
    return [(r[0], "plain"), (r[1], r[2] if len(r) > 2 else None)]


def max_dd(vals):
    """max peak-to-trough drop of the running sum (starts at 0).
    returns (drop, index of the step at the lowest point, index of the last step before the peak; -1 = start)"""
    cum = peak = dd = 0.0
    at = pk = pk_now = -1
    for i, v in enumerate(vals):
        cum += v
        if cum > peak:
            peak = cum
            pk_now = i
        if peak - cum > dd:
            dd = peak - cum
            at = i
            pk = pk_now
    return dd, at, pk


def sorted_trades(R):
    return sorted(R.trades, key=lambda t: (t.t_close, t.id))


def pf_text(gw, gl):
    return ("%.2f" % (gw / gl)) if gl > 0 else "-"


def build_headline(R):
    net = R.final - R.capital
    pct = net * 100.0 / R.capital if R.capital else 0.0
    return ("Start %s$   ->   FINAL BALANCE %s$     (%+.2f$  =  %+.1f%%)     |     max drawdown -%.1f%%  (-%.2f$)" % (
        _n(R.capital), _n(R.final), net, pct, R.st["dd_pct"], R.st["dd"]))


def _n(v):
    return "%.2f" % v


def build_stats(R):
    out = []
    st, c = R.st, R.cfg
    tr = sorted_trades(R)
    net = R.final - R.capital
    pct = net * 100.0 / R.capital if R.capital else 0.0
    days = max(1.0, (R.we - R.ws) / 86400.0)
    out.append(("Starting capital", usd(R.capital)))
    out.append(("FINAL BALANCE (end of period)", "%.2f$   (open trades, if any, closed at the last price)" % R.final))
    out.append(("Net result", "%+.2f$   =   %+.1f%%" % (net, pct)))
    out.append(("Period", "%.0f days   (%s  ->  %s Tehran)" % (days, qb.fmt_local(R.ws), qb.fmt_local(R.we))))
    if R.capital > 0 and R.final > 0 and days >= 20:
        mret = (R.final / R.capital) ** (30.4375 / days) - 1.0
        out.append(("Average monthly return (compounded)", "%+.1f%%" % (mret * 100.0)))
    if R.st["wiped"]:
        out.append(("ACCOUNT WIPED OUT", "balance reached zero - the run stopped", "neg"))
    out.append(("MAX DRAWDOWN  (equity, floating included)",
                "-%.2f$   (%s Tehran)" % (st["dd"], qb.fmt_local(st["dd_t"]))))
    out.append(("MAX DRAWDOWN in % of the peak",
                "-%.1f%%   (-%.2f$ at that moment, %s Tehran)" % (st["dd_pct"], st["dd_pct_abs"],
                                                                 qb.fmt_local(st["dd_pct_t"]))))
    out.append(("Lowest equity", "%.2f$   (%s Tehran)" % (st["min_eq"], qb.fmt_local(st["min_eq_t"]))))
    out.append(("Peak margin used  (leverage 1:%g, %g oz per lot)" % (c["leverage"], c["contract"]),
                "%.2f$   (%s Tehran)" % (st["peak_marg"], qb.fmt_local(st["peak_marg_t"]))))
    if st["min_ml"] is not None:
        out.append(("Lowest margin level", "%.0f%%   (%s Tehran)   |   broker stop-out at %g%%" % (
            st["min_ml"], qb.fmt_local(st["min_ml_t"]), c["stopout"])))
    out.append(("Broker stop-outs / orders refused for no margin", "%d / %d" % (st["stopouts"], st["rejected"])))

    w = [t for t in tr if t.pnl > 0]
    lo = [t for t in tr if t.pnl <= 0]
    gw = sum(t.pnl for t in w)
    gl = -sum(t.pnl for t in lo)
    out.append(("Positions closed  (base + pyramid steps)", str(len(tr))))
    if tr:
        out.append(("Win rate  (profit > 0)", "%.1f%%   (%d win / %d loss)" % (len(w) * 100.0 / len(tr), len(w), len(lo))))
        pf = (gw / gl) if gl > 0 else None
        out.append(("Profit factor", pf_text(gw, gl), None if pf is None else ("pos" if pf > 1 else "neg" if pf < 1 else "zero")))
        out.append(("Average win / average loss", "%+.2f$ / %+.2f$" % (gw / len(w) if w else 0.0,
                                                                      -(gl / len(lo)) if lo else 0.0)))
        out.append(("Best / worst position", "%+.2f$ / %+.2f$" % (max(t.pnl for t in tr), min(t.pnl for t in tr))))
        run = best = 0
        for t in tr:
            if t.pnl <= 0:
                run += 1
                best = max(best, run)
            else:
                run = 0
        out.append(("Max consecutive losing positions", str(best)))
        rs = {}
        for t in tr:
            rs[t.reason] = rs.get(t.reason, 0) + 1
        out.append(("Exits", "   ".join("%s %d" % (k, rs[k]) for k in ("TP", "TRAIL", "SL", "TIME", "STOPOUT", "END") if k in rs)))
    if c.get("time_stop_bars", 0) > 0:
        out.append(("Time stop: lone base trades cut", "%d   (after %d M15 candles below %gR)" % (
            st["time_stops"], c["time_stop_bars"], c["time_stop_r"])))
    if c.get("blocked_hours") or c.get("blocked_weekdays"):
        out.append(("Entry checks skipped by the hour / weekday filter", str(st["blocked_n"])))
    out.append(("Base entries opened", "%d     (Keltner / Ichimoku / Donchian / MACD: %s)" % (
        st["base_n"], " / ".join(str(sum(1 for t in tr if t.eng == m and t.kind == "BASE")) for m in range(4)))))
    out.append(("Pyramid steps opened  (1.5R / 2.5R)", "%d / %d" % (st["pyr1"], st["pyr2"])))
    out.append(("50% partial-close steps done at 2R", str(st["partials"])))
    if st["base_lots"]:
        bl = st["base_lots"]
        out.append(("Base lot  (min / average / max)", "%g / %.3f / %g" % (min(bl), sum(bl) / len(bl), max(bl))))
        avd = sum(st["base_dist"]) / len(st["base_dist"])
        risk_mode = c.get("sizing_mode", "risk") == "risk"
        need = max(c["broker_min_lot"], c["robot_min_lot"]) * avd * c["contract"] * 100.0 / c["base_risk"] \
            if c["base_risk"] > 0 else 0.0
        if risk_mode:
            out.append(("Base entries pushed up to the minimum lot",
                        "%d of %d%s" % (st["forced_min"], st["base_n"],
                                        ("   (real risk there: %.1f%% instead of %g%%)" % (
                                            st["risk_forced_sum"] / st["forced_min"], c["base_risk"])) if st["forced_min"] else "")))
            out.append(("Capital where %g%% base risk fits the minimum lot" % c["base_risk"],
                        "about %.0f$   (average stop %.2f$ = %.1f pips)" % (need, avd, avd / qb.PIP)))
    if R.n_open_end:
        out.append(("Open at the end of the period (closed at last price)", str(R.n_open_end)))
    return out


def build_engines(R):
    tr = R.trades
    net_all = sum(t.pnl for t in tr)
    rows = []
    T = [0, 0, 0, 0, 0.0, 0.0, 0.0]
    for m in range(4):
        ts = [t for t in tr if t.eng == m]
        w = [t for t in ts if t.pnl > 0]
        gw = sum(t.pnl for t in w)
        gl = -sum(t.pnl for t in ts if t.pnl <= 0)
        net = sum(t.pnl for t in ts)
        base = sum(1 for t in ts if t.kind == "BASE")
        wr = ("%.1f%%" % (len(w) * 100.0 / len(ts))) if ts else "-"
        rows.append((qb.ENGINE_NAMES[m] + ("" if R.cfg["engines"][m] else " (off)"), len(ts), base, len(ts) - base, wr,
                     pf_text(gw, gl), "%+.2f$" % net,
                     ("%.0f%%" % (net * 100.0 / net_all)) if net_all else "-"))
        T[0] += len(ts); T[1] += base; T[2] += len(ts) - base; T[3] += len(w); T[4] += gw; T[5] += gl; T[6] += net
    wr = ("%.1f%%" % (T[3] * 100.0 / T[0])) if T[0] else "-"
    rows.append(("TOTAL", T[0], T[1], T[2], wr, pf_text(T[4], T[5]), "%+.2f$" % T[6], "100%" if net_all else "-"))
    return rows


def build_months(R):
    groups = {}
    for t in R.trades:
        groups.setdefault(qb.fmt_local(t.t_close, "%Y-%m"), []).append(t)
    out = []
    worst = 0.0
    nt = nw = 0
    for k in sorted(R.months):
        m = R.months[k]
        ts = groups.get(k, [])
        w = sum(1 for t in ts if t.pnl > 0)
        net = m["end"] - m["start"]
        out.append((k, usd(m["start"]), usd(m["end"]), "%+.2f$" % net,
                    ("%+.1f%%" % (net * 100.0 / m["start"])) if m["start"] > 0 else "-",
                    len(ts), ("%.0f%%" % (w * 100.0 / len(ts))) if ts else "-", "-%.1f%%" % m["dd_pct"]))
        worst = max(worst, m["dd_pct"])
        nt += len(ts)
        nw += w
    if out:
        net = R.final - R.capital
        out.append(("TOTAL", usd(R.capital), usd(R.final), "%+.2f$" % net,
                    ("%+.1f%%" % (net * 100.0 / R.capital)) if R.capital else "-", nt,
                    ("%.0f%%" % (nw * 100.0 / nt)) if nt else "-", "worst -%.1f%%" % worst))
    return out


def build_days(R):
    groups = {}
    for t in sorted_trades(R):
        groups.setdefault(qb.fmt_local(t.t_close, "%Y-%m-%d"), []).append(t)
    out = []
    tn = tw = tl = 0
    tot = 0.0
    for k in sorted(groups):
        ts = groups[k]
        w = sum(1 for t in ts if t.pnl > 0)
        net = sum(t.pnl for t in ts)
        out.append((k, len(ts), w, len(ts) - w, "%+.2f$" % net, usd(ts[-1].bal_after)))
        tn += len(ts); tw += w; tl += len(ts) - w; tot += net
    if out:
        out.append(("TOTAL", tn, tw, tl, "%+.2f$" % tot, usd(R.final)))
    return out


TR_NAMES = ("id", "closed (Tehran)", "engine", "side", "step", "lot", "entry", "exit", "exit by", "$", "R")


def tree_rows(R):
    rows = []
    for t in sorted_trades(R):
        rows.append(("%d" % t.id, qb.fmt_local(t.t_close), qb.ENGINE_NAMES[t.eng], t.side, t.kind, "%g" % t.lot,
                     "%.*f" % (R.digits, t.entry), "%.*f" % (R.digits, t.exit), t.reason,
                     "%+.2f" % t.pnl, "%+.2f" % t.r))
    return rows


def equity_curve(R):
    """balance after every realized event, as profit since the start (like the old panel)"""
    cum = [0.0]
    for _t, b in R.curve[1:]:
        cum.append(b - R.capital)
    vals = [cum[i + 1] - cum[i] for i in range(len(cum) - 1)]
    dd, at, pk = max_dd(vals)
    return cum, pk, at


ANA_COLS = ("Group", "Entries", "Win rate", "Net R", "Avg R", "Net $", "Net R  1st half", "Net R  2nd half")
WD_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _bucket(v, edges, labels):
    for e, lab in zip(edges, labels):
        if v < e:
            return lab
    return labels[-1]


def build_analysis(R):
    """where do the entries win / lose: by server hour, weekday, side, engine, H4 ADX and chop.
    R = result in units of the entry's own risk (so later, bigger-balance entries do not count more)."""
    g = qb.entry_groups(R)
    if not g:
        return []
    mid = (R.ws + R.we) / 2.0
    adx_l = ("ADX < 20", "ADX 20-25", "ADX 25-30", "ADX 30-40", "ADX 40+")
    chop_l = ("chop < 30", "chop 30-40", "chop 40-45", "chop 45+")
    dims = (
        ("BY SERVER HOUR (hour of the entry, broker time)", lambda r: (r["hour"], "%02d:00 - %02d:59" % (r["hour"], r["hour"]))),
        ("BY WEEKDAY (broker time)", lambda r: (r["wd"], WD_NAMES[r["wd"]])),
        ("BY SIDE", lambda r: (0 if r["side"] == "BUY" else 1, r["side"])),
        ("BY ENGINE", lambda r: (r["eng"], qb.ENGINE_NAMES[r["eng"]])),
        ("BY H4 ADX AT ENTRY", lambda r: (adx_l.index(_bucket(r["adx"], (20, 25, 30, 40), adx_l)),
                                          _bucket(r["adx"], (20, 25, 30, 40), adx_l))),
        ("BY CHOP AT ENTRY", lambda r: (chop_l.index(_bucket(r["chop"], (30, 40, 45), chop_l)),
                                        _bucket(r["chop"], (30, 40, 45), chop_l))),
    )
    rows = []
    for title, fn in dims:
        rows.append(([title] + [""] * 7, "total"))
        buckets = {}
        for r in g:
            k, lab = fn(r)
            buckets.setdefault((k, lab), []).append(r)
        for (k, lab) in sorted(buckets):
            rs = buckets[(k, lab)]
            n = len(rs)
            w = sum(1 for r in rs if r["pnl"] > 0)
            tr_ = sum(r["r"] for r in rs)
            h1 = sum(r["r"] for r in rs if r["t"] < mid)
            h2 = sum(r["r"] for r in rs if r["t"] >= mid)
            rows.append(([lab, n, "%.0f%%" % (w * 100.0 / n), "%+.1fR" % tr_, "%+.2fR" % (tr_ / n),
                          "%+.2f$" % sum(r["pnl"] for r in rs), "%+.1fR" % h1, "%+.1fR" % h2], None))
    return rows


ENG_COLS = ("Engine", "Trades", "Base", "Pyramid", "Win rate", "Profit factor", "Net $", "Share of profit")
MON_COLS = ("Month", "Start $", "End $", "Net $", "Return", "Trades", "Win rate", "Max DD in month")
DAY_COLS = ("Day", "Trades", "Win", "Loss", "Net $", "Balance at day end")
NOTES = ("Lots are sized from the BALANCE exactly like the robot (risk % of the balance, floor to the lot step, "
         "minimum lot), so the result depends on the starting capital. A position = one base entry or one pyramid "
         "step; partial closes at 2R are added to the position they belong to. Drawdown includes floating "
         "profit/loss (worst price of each tick path). Candle data has no ticks: the path inside a 1-minute candle "
         "is assumed (low first if the candle closed up, high first if it closed down). No swap. A 'day' is a "
         "Tehran calendar day. Backtest on historical data; past results do not guarantee future results.")


class Report:
    M = 36

    def __init__(self, robot):
        self.p = Pdf()
        self.ind = (robot or "").strip()
        self.cw = self.p.W - 2 * self.M
        self.first_page()

    def head_text(self):
        return "DIAMO Backtest" + ((" - " + self.ind) if self.ind else "")

    def brand(self, x, y, size, dark=False):
        g, sv = (GOLD_D, SILVER_D) if dark else (GOLD, SILVER)
        for t, c in (("DIA", g), ("MO", sv), (" Backtest", sv)):
            self.p.text(x, y, t, size, True, c)
            x += tw(t, size, True)
        return x

    def first_page(self):
        p = self.p
        p.new_page()
        bh = 88
        p.rect(0, 0, p.W, bh, fill=BAND)
        self.brand(self.M, 40, 26)
        if self.ind:
            p.text(self.M, 66, "Robot:", 10, False, (0.55, 0.62, 0.72))
            p.text(self.M + tw("Robot:  ", 10), 66, self.ind, 15, True, SKY)
        isz = 62
        p.image(p.W - self.M - isz, (bh - isz) / 2.0, isz, isz * ICON_H / float(ICON_W))
        stamp = datetime.datetime.now().strftime("Report created %Y-%m-%d %H:%M")
        p.text(p.W - self.M - isz - 14 - tw(stamp, 8), 40, stamp, 8, False, (0.62, 0.68, 0.78))
        p.line(0, bh, p.W, bh, GOLD, 1.6)
        p.line(p.W * 0.30, bh, p.W * 0.62, bh, SKY, 1.6)
        self.y = bh + 18

    def cont_page(self):
        p = self.p
        p.new_page()
        x = self.brand(self.M, 28, 10, True)
        if self.ind:
            p.text(x, 28, " - " + self.ind, 10, True, SKY_D)
        p.line(self.M, 34, p.W - self.M, 34, GOLD_D, 1.0)
        self.y = 50

    def ensure(self, h):
        if self.y + h > self.p.H - 46:
            self.cont_page()

    def para(self, lines, size=8, color=(0.35, 0.35, 0.35), lead=11):
        for ln in lines:
            words, cur = str(ln).split(), ""
            for w in words:
                t = (cur + " " + w).strip()
                if tw(t, size) > self.cw and cur:
                    self.ensure(lead)
                    self.p.text(self.M, self.y + size, cur, size, False, color)
                    self.y += lead
                    cur = w
                else:
                    cur = t
            if cur:
                self.ensure(lead)
                self.p.text(self.M, self.y + size, cur, size, False, color)
                self.y += lead

    def section(self, title, need=60):
        self.ensure(need)
        self.y += 10
        self.p.text(self.M, self.y + 11, title, 12, True, NAVY)
        self.p.line(self.M, self.y + 17, self.p.W - self.M, self.y + 17, GOLD, 1.2)
        self.y += 26

    def key_box(self, d):
        """big box: starting capital -> final balance"""
        p = self.p
        h = 74
        self.ensure(h + 10)
        p.rect(self.M, self.y, self.cw, h, fill=(0.93, 0.96, 0.99), stroke=(0.62, 0.72, 0.85), lw=0.8)
        colw = self.cw / 3.0
        items = (("Starting capital", d["k_start"], None), ("FINAL BALANCE", d["k_final"], d["k_kind"]),
                 ("Max drawdown", d["k_dd"], "neg"))
        for i, (lab, val, kind) in enumerate(items):
            x = self.M + i * colw + 12
            p.text(x, self.y + 20, lab, 9, False, (0.40, 0.45, 0.52))
            p.text(x, self.y + 44, val, 17, True, PDF_COL[kind] if kind in PDF_COL else PDF_COL["plain"])
        p.text(self.M + 12, self.y + 64, d["k_sub"], 8.5, False, (0.30, 0.35, 0.42))
        self.y += h + 6

    def _cell(self, x, y, w, rh, content, align, size, bold_row, default):
        text, force = content if isinstance(content, tuple) else (content, None)
        items = []
        for piece, kind in colorize(text, force):
            b = bold_row or kind in ("pos", "neg", "zero")
            items.append((piece, b, PDF_COL[kind] if kind else default))
        total = sum(tw(t, size, b) for t, b, _ in items)
        cx = x + 5 if align == "l" else x + (w - total) / 2.0 if align == "c" else x + w - 5 - total
        for t, b, c in items:
            self.p.text(cx, y + rh / 2.0 + size * 0.35, t, size, b, c)
            cx += tw(t, size, b)

    def table(self, headers, rows, fracs, aligns, size=8.5, rh=16):
        tot = float(sum(fracs))
        ws = [self.cw * f / tot for f in fracs]
        xs = [self.M + sum(ws[:i]) for i in range(len(ws))]

        def head():
            self.p.rect(self.M, self.y, self.cw, rh, fill=(0.89, 0.92, 0.95))
            for x, w, h, a in zip(xs, ws, headers, aligns):
                self._cell(x, self.y, w, rh, (h, "plain"), a, size, True, PDF_COL["plain"])
            self.y += rh

        self.ensure(rh * 3)
        head()
        for n, (cells, kind) in enumerate(rows):
            if self.y + rh > self.p.H - 46:
                self.cont_page()
                head()
            bg = (0.92, 0.94, 0.97) if kind == "total" else (0.99, 0.94, 0.93) if kind == "key" else \
                ((1, 1, 1), (0.97, 0.98, 0.99))[n % 2]
            self.p.rect(self.M, self.y, self.cw, rh, fill=bg)
            dflt = (0.57, 0.17, 0.13) if kind == "key" else PDF_COL["plain"]
            for x, w, c, a in zip(xs, ws, cells, aligns):
                self._cell(x, self.y, w, rh, c, a, size, kind in ("total", "key"), dflt)
            self.p.line(self.M, self.y + rh, self.M + self.cw, self.y + rh, (0.88, 0.90, 0.93), 0.4)
            self.y += rh
        self.y += 4

    def chart(self, cum, pk, at, h=160):
        p = self.p
        self.ensure(h + 30)
        lm, rm, tm, bm = 52, 10, 8, 20
        x0, y0 = self.M + lm, self.y + tm
        w, hh = self.cw - lm - rm, h - tm - bm
        lo, hi = min(cum), max(cum)
        if hi - lo < 1e-9:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.08
        lo, hi = lo - pad, hi + pad
        n = len(cum) - 1

        def X(i):
            return x0 + (w * i / n if n else 0)

        def Y(v):
            return y0 + hh * (1 - (v - lo) / (hi - lo))
        p.rect(x0, y0, w, hh, stroke=(0.8, 0.83, 0.87), lw=0.6)
        for k in range(5):
            v = lo + (hi - lo) * k / 4.0
            p.line(x0, Y(v), x0 + w, Y(v), (0.92, 0.93, 0.95), 0.4)
            lab = "%+.0f$" % v
            p.text(x0 - 4 - tw(lab, 7), Y(v) + 2.5, lab, 7, False, (0.4, 0.4, 0.4))
        if lo < 0 < hi:
            p.line(x0, Y(0), x0 + w, Y(0), (0.45, 0.45, 0.45), 0.8, dash=3)
        step = max(1, n // 1500)
        idx = list(range(0, n + 1, step))
        if idx[-1] != n:
            idx.append(n)
        p.poly([(X(i), Y(cum[i])) for i in idx], (0.16, 0.38, 0.67), 1.1)
        if at >= 0:
            seg = list(range(pk + 1, at + 2, step))
            if seg[-1] != at + 1:
                seg.append(at + 1)
            p.poly([(X(i), Y(cum[i])) for i in seg], PDF_COL["neg"], 2.0)
        p.text(x0, y0 + hh + 13, "start", 7, False, (0.4, 0.4, 0.4))
        lab = "%d realized events (closing order)  -  profit since the starting capital" % n
        p.text(x0 + w - tw(lab, 7), y0 + hh + 13, lab, 7, False, (0.4, 0.4, 0.4))
        if at >= 0:
            p.line(x0 + 8, y0 + hh + 10, x0 + 24, y0 + hh + 10, PDF_COL["neg"], 2.0)
            p.text(x0 + 28, y0 + hh + 13, "max drawdown (closed balance)", 7, False, (0.4, 0.4, 0.4))
        self.y += h + 6

    def finish(self, path):
        p = self.p
        total = len(p.pages)
        for i, page in enumerate(p.pages, 1):
            p.cur = page
            p.line(self.M, p.H - 34, p.W - self.M, p.H - 34, (0.85, 0.87, 0.9), 0.5)
            p.text(self.M, p.H - 22, self.head_text(), 7.5, True, (0.45, 0.45, 0.45))
            pg = "Page %d / %d" % (i, total)
            p.text(p.W - self.M - tw(pg, 7.5), p.H - 22, pg, 7.5, False, (0.45, 0.45, 0.45))
        p.save(path, self.head_text())


PDF_ENG_FRAC = (1.2, 0.7, 0.6, 0.7, 0.8, 0.9, 1.1, 1.0)
PDF_MON_FRAC = (0.9, 1.1, 1.1, 1.0, 0.8, 0.7, 0.8, 1.1)
PDF_DAY_FRAC = (1.2, 0.7, 0.6, 0.6, 1.0, 1.3)
TR_FRAC = (0.45, 1.4, 0.9, 0.6, 0.6, 0.55, 0.9, 0.9, 0.7, 0.8, 0.55)


def build_pdf(path, d):
    R = Report(d.get("robot", ""))
    R.para(d["meta"], 8.5, (0.25, 0.25, 0.25), 12)
    R.y += 4
    R.key_box(d)
    R.section("Summary by engine")
    R.table(ENG_COLS, [(list(r), "total" if r[0] == "TOTAL" else None) for r in d["eng"]],
            PDF_ENG_FRAC, ["c"] * 8, 8.5)
    R.section("Statistics / Drawdown")
    R.table(["Metric", "Value"], [(stat_cells(r), "key" if is_key(r[0]) else None) for r in d["stats"]],
            (1.0, 1.0), ["l", "l"], 8.5)
    cum, pk, at = d["eq"]
    if len(cum) > 1:
        R.section("Equity curve (realized, $)", 200)
        R.chart(cum, pk, at)
    if d["months"]:
        R.section("Results by month", 120)
        R.table(MON_COLS, [(list(r), "total" if r[0] == "TOTAL" else None) for r in d["months"]],
                PDF_MON_FRAC, ["c"] * 8, 8.5)
    if d["days"]:
        R.section("Results by day")
        R.table(DAY_COLS, [(list(r), "total" if r[0] == "TOTAL" else None) for r in d["days"]],
                PDF_DAY_FRAC, ["c"] * 6, 8)
    R.y += 4
    R.para([NOTES], 7.5)
    if d.get("with_trades") and d.get("trows"):
        R.cont_page()
        R.section("All positions")
        R.table(list(TR_NAMES), [(list(r), None) for r in d["trows"]], TR_FRAC, ["c"] * 11, 7.5, 12)
    R.finish(path)


def make_tree(parent, cols, widths):
    fr = ttk.Frame(parent)
    tv = ttk.Treeview(fr, columns=cols, show="headings")
    for c, w in zip(cols, widths):
        tv.heading(c, text=c)
        tv.column(c, width=w, anchor="center", stretch=True)
    vs = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
    tv.configure(yscrollcommand=vs.set)
    tv.grid(row=0, column=0, sticky="nsew")
    vs.grid(row=0, column=1, sticky="ns")
    fr.rowconfigure(0, weight=1)
    fr.columnconfigure(0, weight=1)
    tv.tag_configure("win", foreground="#1e8449")
    tv.tag_configure("loss", foreground="#c0392b")
    return fr, tv


class Chart(tk.Canvas):
    """equity curve (realized profit since the start)"""

    def __init__(self, parent):
        super().__init__(parent, background="#ffffff", highlightthickness=0)
        self.data = None
        self.bind("<Configure>", lambda e: self.redraw())

    def show(self, cum, pk, at, capital):
        self.data = (cum, pk, at, capital)
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if not self.data or w < 120 or h < 100:
            return
        cum, pk, at, cap = self.data
        lm, rm, tm, bm = 70, 20, 20, 36
        x0, y0, pw, ph = lm, tm, w - lm - rm, h - tm - bm
        lo, hi = min(cum), max(cum)
        if hi - lo < 1e-9:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.06
        lo, hi = lo - pad, hi + pad
        n = len(cum) - 1

        def X(i):
            return x0 + (pw * i / n if n else 0)

        def Y(v):
            return y0 + ph * (1 - (v - lo) / (hi - lo))
        for k in range(6):
            v = lo + (hi - lo) * k / 5.0
            self.create_line(x0, Y(v), x0 + pw, Y(v), fill="#e6e9ee")
            self.create_text(x0 - 6, Y(v), text="%.0f$" % (cap + v), anchor="e", fill="#555", font=("Segoe UI", 8))
        if lo < 0 < hi:
            self.create_line(x0, Y(0), x0 + pw, Y(0), fill="#888", dash=(4, 3))
            self.create_text(x0 + pw, Y(0) - 8, text="start capital", anchor="e", fill="#888", font=("Segoe UI", 8))
        step = max(1, n // 1500)
        idx = list(range(0, n + 1, step))
        if idx[-1] != n:
            idx.append(n)
        pts = []
        for i in idx:
            pts += [X(i), Y(cum[i])]
        if len(pts) >= 4:
            self.create_line(*pts, fill="#2a61ab", width=2)
        if at >= 0:
            seg = list(range(pk + 1, at + 2, step))
            if seg[-1] != at + 1:
                seg.append(at + 1)
            sp = []
            for i in seg:
                sp += [X(i), Y(cum[i])]
            if len(sp) >= 4:
                self.create_line(*sp, fill="#c0392b", width=3)
        self.create_rectangle(x0, y0, x0 + pw, y0 + ph, outline="#c9d0d8")
        self.create_text(x0, y0 + ph + 14, text="start", anchor="w", fill="#555", font=("Segoe UI", 8))
        self.create_text(x0 + pw, y0 + ph + 14, anchor="e", fill="#555", font=("Segoe UI", 8),
                         text="%d realized events (closing order)   -   y axis = account balance   -   red = max drawdown (closed balance)" % n)


def _g(v):
    return "%g" % v


class ScrollFrame(ttk.Frame):
    """a frame that scrolls vertically (the Settings tab is longer than the window)"""

    def __init__(self, parent):
        super().__init__(parent)
        self.cv = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        vs = ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.cv)
        self.win = self.cv.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(self.win, width=e.width))
        self.cv.bind("<Enter>", lambda e: self.cv.bind_all("<MouseWheel>", self._wheel))
        self.cv.bind("<Leave>", lambda e: self.cv.unbind_all("<MouseWheel>"))

    def _wheel(self, e):
        self.cv.yview_scroll(int(-1 * (e.delta / 120)), "units")


class App(tk.Tk):
    def __init__(self, path=None):
        super().__init__()
        self.title("DIAMO Backtest - " + ROBOT)
        self.geometry("1200x800")
        self.minsize(1000, 620)
        self.q = queue.Queue()
        self.busy = False
        self.cache_key = None
        self.cache = None
        self.first = self.last = None
        self.rows = []
        self.cur_path = ""
        self.report = None
        self.sig_var = tk.BooleanVar(value=False)
        self.cap_var = tk.StringVar(value=_g(DEFAULTS["capital"]))
        self.lev_var = tk.StringVar(value=_g(DEFAULTS["leverage"]))
        self.path_var = tk.StringVar()
        self.off_var = tk.StringVar(value=str(qb.SERVER_UTC_OFFSET))
        self.dst_var = tk.StringVar(value=qb.SERVER_DST or "none")
        self.from_var = tk.StringVar()
        self.to_var = tk.StringVar()
        self.status = tk.StringVar(value="Choose a candle file (CSV / TXT exported from MetaTrader, 1-minute candles).")
        self.big = tk.StringVar(value="")

        st = ttk.Style(self)
        st.configure("Treeview", rowheight=22)

        f1 = ttk.Frame(self, padding=(10, 10, 10, 2))
        f1.pack(fill="x")
        ttk.Label(f1, text="File:").pack(side="left")
        e = ttk.Entry(f1, textvariable=self.path_var)
        e.pack(side="left", fill="x", expand=True, padx=6)
        e.bind("<Return>", lambda ev: self.start("load"))
        ttk.Button(f1, text="Browse...", command=self.browse).pack(side="left")

        f2 = ttk.Frame(self, padding=(10, 4))
        f2.pack(fill="x")
        ttk.Label(f2, text="Capital $:", font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Entry(f2, textvariable=self.cap_var, width=10).pack(side="left", padx=(4, 6))
        ttk.Label(f2, text="Leverage 1:").pack(side="left")
        ttk.Entry(f2, textvariable=self.lev_var, width=6).pack(side="left", padx=(4, 18))
        ttk.Label(f2, text="From (Tehran):").pack(side="left")
        ttk.Entry(f2, textvariable=self.from_var, width=17).pack(side="left", padx=(4, 8))
        ttk.Label(f2, text="To:").pack(side="left")
        ttk.Entry(f2, textvariable=self.to_var, width=17).pack(side="left", padx=(4, 12))
        self.run_btn = ttk.Button(f2, text="Run", command=lambda: self.start("run"))
        self.run_btn.pack(side="left")

        f3 = ttk.Frame(self, padding=(10, 2, 10, 4))
        f3.pack(fill="x")
        ttk.Label(f3, text="Server GMT offset:").pack(side="left")
        ttk.Entry(f3, textvariable=self.off_var, width=5).pack(side="left", padx=(4, 8))
        ttk.Label(f3, text="DST:").pack(side="left")
        ttk.Combobox(f3, textvariable=self.dst_var, values=("US", "EU", "none"), width=6,
                     state="readonly").pack(side="left", padx=(4, 18))
        ttk.Label(f3, text="Quick range:").pack(side="left")
        for txt, n in (("Last 7 days", 7), ("Last 30 days", 30), ("Last 90 days", 90),
                       ("Last 180 days", 180), ("Last 365 days", 365), ("Whole file", None)):
            ttk.Button(f3, text=txt, command=lambda n=n: self.quick(n)).pack(side="left", padx=2)
        ttk.Button(f3, text="Save trades CSV...", command=self.save_csv).pack(side="right")
        ttk.Button(f3, text="Save PDF report...", command=self.save_pdf).pack(side="right", padx=6)
        ttk.Checkbutton(f3, text="all positions in the PDF", variable=self.sig_var).pack(side="right", padx=6)

        self.bigl = tk.Label(self, textvariable=self.big, font=("Segoe UI", 13, "bold"), foreground="#1b3a63",
                             background="#eaf1fb", anchor="w", padx=12, pady=8)
        self.bigl.pack(fill="x", padx=10, pady=(4, 2))
        self.info = ttk.Label(self, textvariable=self.status, justify="left", padding=(10, 0))
        self.info.pack(fill="x")
        self.info.bind("<Configure>", lambda ev: self.info.configure(wraplength=max(300, ev.width - 20)))
        self.warn = ttk.Label(self, text="", foreground="#c0392b", justify="left", padding=(10, 0))
        self.warn.pack(fill="x")
        self.warn.bind("<Configure>", lambda ev: self.warn.configure(wraplength=max(300, ev.width - 20)))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=8)
        fs = ScrollFrame(self.nb)
        self.nb.add(fs, text="  Settings  ")
        self.build_settings(fs.body)
        self.t_stat = ColorTable(self.nb, ("Metric", "Value"), (420, 560), ("w", "w"))
        self.nb.add(self.t_stat, text="  Result / Drawdown  ")
        fa = ttk.Frame(self.nb)
        ttk.Label(fa, foreground="#555", padding=(6, 4), wraplength=1100, justify="left",
                  text="Where the entries lose. R = result in units of the entry's own risk (so later entries with a "
                       "bigger balance do not count more). An entry = a base trade plus its pyramid steps. "
                       "A real weak spot is negative in BOTH halves of the window (last two columns); "
                       "if it is negative in only one half it is probably just luck.").pack(fill="x")
        self.t_ana = ColorTable(fa, ANA_COLS, (170, 70, 80, 90, 80, 100, 110, 110), ("w",) + ("center",) * 7)
        self.t_ana.pack(fill="both", expand=True)
        self.nb.add(fa, text="  Where it loses  ")
        self.t_eng = ColorTable(self.nb, ENG_COLS, (120, 70, 70, 70, 80, 90, 100, 100), ("center",) * 8)
        self.nb.add(self.t_eng, text="  By engine  ")
        self.t_mon = ColorTable(self.nb, MON_COLS, (80, 100, 100, 100, 80, 70, 80, 110), ("center",) * 8)
        self.nb.add(self.t_mon, text="  By month  ")
        self.t_day = ColorTable(self.nb, DAY_COLS, (110, 70, 60, 60, 100, 130), ("center",) * 6)
        self.nb.add(self.t_day, text="  By day  ")
        self.chart = Chart(self.nb)
        self.nb.add(self.chart, text="  Equity curve  ")
        fr, self.t_sig = make_tree(self.nb, TR_NAMES, (50, 130, 80, 60, 60, 60, 80, 80, 70, 80, 60))
        self.nb.add(fr, text="  All positions  ")

        ttk.Label(self, text="Lots are sized from the balance like the robot, so the final result depends on the "
                             "starting capital. Drawdown includes floating profit/loss. No swap. "
                             "Spread / slippage / commission are in Settings (0 = none).",
                  foreground="#555", padding=(10, 0, 10, 8)).pack(fill="x")

        self.load_defaults()
        if path:
            self.path_var.set(path)
            self.after(200, lambda: self.start("load"))

    # ---------------- settings tab ----------------

    def build_settings(self, fr):
        fr.columnconfigure(0, weight=1)
        self.o = {n: tk.StringVar() for n in (
            "base_risk", "pyr1_risk", "pyr2_risk", "max_at_risk", "chop_max", "h4_adx_min", "volcap",
            "robot_min_lot", "robot_max_lot", "broker_min_lot", "broker_max_lot", "lot_step",
            "spread_pips", "slippage_pips", "commission", "contract", "stopout",
            "sl_atr", "tp_atr", "lot_per_step", "margin_per_step", "free_margin_pct")}
        self.sz_mode = tk.StringVar()
        self.eng_vars = [tk.BooleanVar() for _ in range(4)]

        def block(row, title, items):
            lf = ttk.LabelFrame(fr, text=" %s " % title, padding=8)
            lf.grid(row=row, column=0, sticky="ew", padx=8, pady=4)
            for r, (lab, key, hint) in enumerate(items):
                ttk.Label(lf, text=lab).grid(row=r, column=0, sticky="w", padx=(4, 12), pady=2)
                ttk.Entry(lf, textvariable=self.o[key], width=9).grid(row=r, column=1, sticky="w")
                ttk.Label(lf, text=hint, foreground="#666").grid(row=r, column=2, sticky="w", padx=12)

        block(0, "Robot settings (same as the robot's inputs / settings file)", (
            ("Base risk % per entry", "base_risk", "InpBaseRiskPct - risk of every first entry, from the balance"),
            ("Pyramid 1 risk %", "pyr1_risk", "InpPyr1RiskPct - added at +1.5R (0 = off)"),
            ("Pyramid 2 risk %", "pyr2_risk", "InpPyr2RiskPct - added at +2.5R (0 = off)"),
            ("Max engines at risk", "max_at_risk", "InpMaxAtRisk - engines whose stop is not yet at break-even"),
            ("Chop switch (max)", "chop_max", "InpChop_Max - no new entries when choppiness is at or above this"),
            ("H4 ADX minimum", "h4_adx_min", "InpH4_ADX_Min - Keltner, Donchian and MACD need it (Ichimoku does not)"),
            ("Volatility cap (x ATR)", "volcap", "InpVolCap_Ratio - Keltner only"),
            ("Robot min lot", "robot_min_lot", "InpMinLot"),
            ("Robot max lot", "robot_max_lot", "InpMaxLot"),
            ("Stop-loss distance (x ATR)", "sl_atr", "M15 ATR(14) of the last closed candle.  Robot = 2.  1R (pyramid / partial / trailing steps) = this distance"),
            ("Take-profit distance (x ATR)", "tp_atr", "Robot = 8  (= 4R when the stop is 2 ATR)")))
        self.SZ_LABELS = (("risk", "Risk % and stop-loss  (the robot)"),
                          ("step", "Step increase on free margin"),
                          ("pct_free", "Fixed % of free margin per entry"))
        sz = ttk.LabelFrame(fr, text=" Lot sizing method ", padding=8)
        sz.grid(row=1, column=0, sticky="ew", padx=8, pady=4)
        ttk.Label(sz, text="Method").grid(row=0, column=0, sticky="w", padx=(4, 12), pady=2)
        cb = ttk.Combobox(sz, textvariable=self.sz_mode, values=[l for _, l in self.SZ_LABELS], width=34, state="readonly")
        cb.grid(row=0, column=1, sticky="w")
        ttk.Label(sz, text="Risk method uses 'Base risk %' above. In the other two methods the pyramid steps keep the "
                           "ratio  pyramid risk / base risk  of the base lot.", foreground="#666").grid(
            row=0, column=2, sticky="w", padx=12)
        for r_, (lab, key, hint) in enumerate((
                ("Lot per step", "lot_per_step", "'Step' method: lot = lots per step x whole steps in the free margin (at least one step)"),
                ("Free margin per step ($)", "margin_per_step", "'Step' method: e.g. 0.01 lot for every 1000$ of free margin"),
                ("% of free margin per entry", "free_margin_pct", "'% of free margin' method: the margin of one entry = this % of the free margin"))):
            ttk.Label(sz, text=lab).grid(row=r_ + 1, column=0, sticky="w", padx=(4, 12), pady=2)
            ttk.Entry(sz, textvariable=self.o[key], width=9).grid(row=r_ + 1, column=1, sticky="w")
            ttk.Label(sz, text=hint, foreground="#666").grid(row=r_ + 1, column=2, sticky="w", padx=12)
        eb = ttk.LabelFrame(fr, text=" Engines ", padding=8)
        eb.grid(row=2, column=0, sticky="ew", padx=8, pady=4)
        for i, nm in enumerate(qb.ENGINE_NAMES):
            ttk.Checkbutton(eb, text=nm, variable=self.eng_vars[i]).pack(side="left", padx=12)
        block(3, "Broker / account", (
            ("Broker min lot", "broker_min_lot", "SYMBOL_VOLUME_MIN of your gold symbol"),
            ("Broker lot step", "lot_step", "SYMBOL_VOLUME_STEP"),
            ("Broker max lot", "broker_max_lot", "SYMBOL_VOLUME_MAX"),
            ("Contract size (oz per lot)", "contract", "gold = 100"),
            ("Stop-out level %", "stopout", "margin level at which the broker starts closing trades")))
        block(4, "Costs", (
            ("Spread (pips)", "spread_pips", "1 pip = 0.1 on gold, so a 0.25$ spread = 2.5.  Buys open at the ask, sells close at the ask"),
            ("Slippage on stops (pips)", "slippage_pips", "extra loss on every stop-loss exit.  0 = none"),
            ("Commission $ per lot", "commission", "charged on every lot that is closed.  0 = none")))
        self.f_hours, self.f_days = tk.StringVar(), tk.StringVar()
        self.f_tsb, self.f_tsr, self.f_be = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.f_buy, self.f_sell = tk.BooleanVar(), tk.BooleanVar()
        fb = ttk.LabelFrame(fr, text=" Filters and loss cutting (optional - empty / 0 = off = exactly like the robot) ", padding=8)
        fb.grid(row=5, column=0, sticky="ew", padx=8, pady=4)
        rows_ = (("No new entries in server hours", self.f_hours, "e.g.  0,1,2,22   (broker server time, 0-23)"),
                 ("No new entries on weekdays", self.f_days, "e.g.  4   (0 = Mon ... 4 = Fri, 6 = Sun)"),
                 ("Time stop: after N M15 candles", self.f_tsb, "close a lone base trade (no pyramid yet) that is still below the R below.  0 = off"),
                 ("   ... if it is below (R)", self.f_tsr, "e.g. 0.5"),
                 ("Early break-even at (R)", self.f_be, "move the stop to the entry price at this R.  0 = off (the robot does it at 1.5R with the pyramid)"))
        for r_, (lab, var, hint) in enumerate(rows_):
            ttk.Label(fb, text=lab).grid(row=r_, column=0, sticky="w", padx=(4, 12), pady=2)
            ttk.Entry(fb, textvariable=var, width=14).grid(row=r_, column=1, sticky="w")
            ttk.Label(fb, text=hint, foreground="#666").grid(row=r_, column=2, sticky="w", padx=12)
        sd = ttk.Frame(fb)
        sd.grid(row=len(rows_), column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Checkbutton(sd, text="allow BUY entries", variable=self.f_buy).pack(side="left", padx=(4, 16))
        ttk.Checkbutton(sd, text="allow SELL entries", variable=self.f_sell).pack(side="left")
        bb = ttk.Frame(fr)
        bb.grid(row=6, column=0, sticky="w", padx=8, pady=8)
        ttk.Button(bb, text="Apply && Run", command=lambda: self.start("run")).pack(side="left")
        ttk.Button(bb, text="Reset to robot defaults", command=self.load_defaults).pack(side="left", padx=10)
        ttk.Label(bb, text="Changes affect this run only; quad_backtest.py is never modified.",
                  foreground="#666").pack(side="left", padx=10)

    def load_defaults(self):
        for n, var in self.o.items():
            var.set(_g(DEFAULTS[n]))
        for v, on in zip(self.eng_vars, DEFAULTS["engines"]):
            v.set(bool(on))
        self.sz_mode.set(dict(self.SZ_LABELS)[DEFAULTS["sizing_mode"]])
        self.f_hours.set(",".join(str(h) for h in DEFAULTS["blocked_hours"]))
        self.f_days.set(",".join(str(h) for h in DEFAULTS["blocked_weekdays"]))
        self.f_tsb.set("0")
        self.f_tsr.set(_g(DEFAULTS["time_stop_r"]))
        self.f_be.set("0")
        self.f_buy.set(bool(DEFAULTS["allow_buy"]))
        self.f_sell.set(bool(DEFAULTS["allow_sell"]))

    def read_cfg(self):
        def num(s, name, lo=0.0, integer=False):
            try:
                v = float(str(s).strip().replace(",", "."))
            except ValueError:
                raise ValueError("%s must be a number." % name)
            if v < lo:
                raise ValueError("%s must be at least %g." % (name, lo))
            return int(v) if integer else v

        o = self.o
        cfg = dict(DEFAULTS)
        cfg["capital"] = num(self.cap_var.get(), "Capital", lo=1.0)
        cfg["leverage"] = num(self.lev_var.get(), "Leverage", lo=1.0)
        cfg["base_risk"] = num(o["base_risk"].get(), "Base risk %")
        cfg["pyr1_risk"] = num(o["pyr1_risk"].get(), "Pyramid 1 risk %")
        cfg["pyr2_risk"] = num(o["pyr2_risk"].get(), "Pyramid 2 risk %")
        cfg["max_at_risk"] = num(o["max_at_risk"].get(), "Max engines at risk", lo=1, integer=True)
        cfg["chop_max"] = num(o["chop_max"].get(), "Chop switch")
        cfg["h4_adx_min"] = num(o["h4_adx_min"].get(), "H4 ADX minimum")
        cfg["volcap"] = num(o["volcap"].get(), "Volatility cap")
        cfg["robot_min_lot"] = num(o["robot_min_lot"].get(), "Robot min lot")
        cfg["robot_max_lot"] = num(o["robot_max_lot"].get(), "Robot max lot", lo=0.001)
        cfg["broker_min_lot"] = num(o["broker_min_lot"].get(), "Broker min lot", lo=0.001)
        cfg["broker_max_lot"] = num(o["broker_max_lot"].get(), "Broker max lot", lo=0.001)
        cfg["lot_step"] = num(o["lot_step"].get(), "Broker lot step", lo=0.001)
        cfg["contract"] = num(o["contract"].get(), "Contract size", lo=1.0)
        cfg["stopout"] = num(o["stopout"].get(), "Stop-out level")
        cfg["spread_pips"] = num(o["spread_pips"].get(), "Spread")
        cfg["slippage_pips"] = num(o["slippage_pips"].get(), "Slippage")
        cfg["commission"] = num(o["commission"].get(), "Commission")
        cfg["engines"] = tuple(bool(v.get()) for v in self.eng_vars)

        def int_list(txt, name, lo, hi):
            out = []
            for part in re.split(r"[,; ]+", txt.strip()):
                if not part:
                    continue
                try:
                    v = int(part)
                except ValueError:
                    raise ValueError("%s: '%s' is not a whole number." % (name, part))
                if v < lo or v > hi:
                    raise ValueError("%s: %d is outside %d-%d." % (name, v, lo, hi))
                out.append(v)
            return tuple(sorted(set(out)))
        cfg["blocked_hours"] = int_list(self.f_hours.get(), "Server hours", 0, 23)
        cfg["blocked_weekdays"] = int_list(self.f_days.get(), "Weekdays", 0, 6)
        cfg["time_stop_bars"] = num(self.f_tsb.get(), "Time stop candles", integer=True)
        cfg["time_stop_r"] = num(self.f_tsr.get(), "Time stop R")
        cfg["early_be_r"] = num(self.f_be.get(), "Early break-even R")
        cfg["sl_atr"] = num(o["sl_atr"].get(), "Stop-loss distance", lo=0.1)
        cfg["tp_atr"] = num(o["tp_atr"].get(), "Take-profit distance", lo=0.1)
        cfg["sizing_mode"] = {l: k for k, l in self.SZ_LABELS}.get(self.sz_mode.get(), "risk")
        cfg["lot_per_step"] = num(o["lot_per_step"].get(), "Lot per step", lo=0.001)
        cfg["margin_per_step"] = num(o["margin_per_step"].get(), "Free margin per step", lo=1.0)
        cfg["free_margin_pct"] = num(o["free_margin_pct"].get(), "% of free margin", lo=0.01)
        cfg["allow_buy"] = bool(self.f_buy.get())
        cfg["allow_sell"] = bool(self.f_sell.get())
        if not (cfg["allow_buy"] or cfg["allow_sell"]):
            raise ValueError("Allow at least one side (BUY or SELL).")
        if not any(cfg["engines"]):
            raise ValueError("Switch on at least one engine.")
        return cfg

    # ---------------- actions ----------------

    def browse(self):
        p = filedialog.askopenfilename(
            title="Choose the candle file (CSV/TXT)",
            filetypes=[("CSV / TXT", "*.csv *.txt"), ("All files", "*.*")])
        if p:
            self.path_var.set(p)
            self.start("load")

    def quick(self, days):
        if self.last is None:
            messagebox.showinfo("DIAMO", "Load a file first.")
            return
        s = self.first if days is None else max(self.first, self.last - days * 86400)
        self.from_var.set(qb.fmt_local(s))
        self.to_var.set(qb.fmt_local(self.last))
        self.start("run")

    def start(self, kind):
        if self.busy:
            return
        path = self.path_var.get().strip().strip('"')
        if not path or not os.path.isfile(path):
            messagebox.showwarning("DIAMO", "Choose a valid candle file first.")
            return
        try:
            off = float(self.off_var.get().strip().replace(",", "."))
        except ValueError:
            messagebox.showwarning("DIAMO", "Server GMT offset must be a number (e.g. 2 or 3).")
            return
        if off == int(off):
            off = int(off)
        cfg = None
        if kind == "run":
            try:
                cfg = self.read_cfg()
            except ValueError as e:
                messagebox.showwarning("DIAMO settings", str(e))
                return
        self.busy = True
        self.run_btn.config(state="disabled")
        self.status.set("Working ... (a one-year 1-minute file can take about a minute the first time)")
        self.warn.config(text="")
        args = (kind, path, off, self.dst_var.get(), self.from_var.get(), self.to_var.get(), cfg)
        threading.Thread(target=self.worker, args=args, daemon=True).start()
        self.after(150, self.poll)

    # ---------------- background work ----------------

    def worker(self, kind, path, off, dst, wf, wt, cfg):
        try:
            t0 = time.time()
            key = (path, os.path.getmtime(path), off, dst)
            if key != self.cache_key:
                qb.SERVER_UTC_OFFSET = off
                qb.SERVER_DST = "" if dst == "none" else dst
                qb._off_cache.clear()
                bars, digits, bad = qb.read_bars(path)
                prep = qb.prepare(bars)
                self.cache = (bars, digits, bad, prep)
                self.cache_key = key
            bars, digits, bad, prep = self.cache
            first, last = bars[0][0], bars[-1][0]
            if kind == "load":
                self.q.put(("loaded", path, first, last, len(bars), bad, prep["tf_s"]))
                return
            ws = qb.parse_local(wf) if wf.strip() else first
            we = qb.parse_local(wt) if wt.strip() else last
            if we <= ws:
                raise ValueError("'To' must be later than 'From'.")
            R = qb.run(bars, digits, ws, we, cfg, prep)
            on = " + ".join(n for n, e in zip(qb.ENGINE_NAMES, cfg["engines"]) if e)
            info = ("Window (Tehran): %s  ->  %s      Data: %s  ->  %s  (%d candles, %d min%s)      server GMT%+g%s\n"
                    "Engines: %s      risk %g%% + pyramids %g%% / %g%%      spread %g pips      slippage %g      "
                    "commission %g$/lot      leverage 1:%g      (%.1f s)" % (
                        qb.fmt_local(ws), qb.fmt_local(we), qb.fmt_local(first), qb.fmt_local(last), len(bars),
                        prep["tf_s"] // 60, (", %d unreadable rows skipped" % bad) if bad else "", off,
                        (" + %s DST" % qb.SERVER_DST) if qb.SERVER_DST else "", on, cfg["base_risk"],
                        cfg["pyr1_risk"], cfg["pyr2_risk"], cfg["spread_pips"], cfg["slippage_pips"],
                        cfg["commission"], cfg["leverage"], time.time() - t0))
            ftxt = []
            if cfg["blocked_hours"]:
                ftxt.append("no hours %s" % ",".join(map(str, cfg["blocked_hours"])))
            if cfg["blocked_weekdays"]:
                ftxt.append("no weekdays %s" % ",".join(WD_NAMES[d] for d in cfg["blocked_weekdays"]))
            if not cfg["allow_buy"] or not cfg["allow_sell"]:
                ftxt.append("BUY only" if not cfg["allow_sell"] else "SELL only")
            if cfg["time_stop_bars"] > 0:
                ftxt.append("time stop %d candles < %gR" % (cfg["time_stop_bars"], cfg["time_stop_r"]))
            if cfg["early_be_r"] > 0:
                ftxt.append("early BE at %gR" % cfg["early_be_r"])
            if ftxt:
                info += "\nFilters: " + "   |   ".join(ftxt)
            szt = {"risk": "risk %g%% of the balance" % cfg["base_risk"],
                   "step": "step: %g lot per %g$ of free margin" % (cfg["lot_per_step"], cfg["margin_per_step"]),
                   "pct_free": "%g%% of the free margin per entry" % cfg["free_margin_pct"]}[cfg["sizing_mode"]]
            info += "\nStop %g ATR   |   take-profit %g ATR   |   lot sizing: %s" % (cfg["sl_atr"], cfg["tp_atr"], szt)
            stats = build_stats(R)
            eng = build_engines(R)
            months = build_months(R)
            days = build_days(R)
            cum, pk, at = equity_curve(R)
            trows = tree_rows(R)
            net = R.final - R.capital
            meta = ["Window (Tehran): %s  ->  %s" % (qb.fmt_local(ws), qb.fmt_local(we)),
                    "Data: %s  ->  %s  (%d candles)    |    server GMT%+g%s" % (
                        qb.fmt_local(first), qb.fmt_local(last), len(bars), off,
                        (" + %s DST" % qb.SERVER_DST) if qb.SERVER_DST else ""),
                    "Engines: %s    |    base risk %g%%    |    pyramids %g%% / %g%%    |    max engines at risk %d    |    "
                    "chop < %g    |    H4 ADX >= %g" % (on, cfg["base_risk"], cfg["pyr1_risk"], cfg["pyr2_risk"],
                                                     cfg["max_at_risk"], cfg["chop_max"], cfg["h4_adx_min"]),
                    "Spread %g pips    |    slippage %g pips    |    commission %g$ per lot    |    leverage 1:%g    |    "
                    "broker min lot %g, step %g" % (cfg["spread_pips"], cfg["slippage_pips"], cfg["commission"],
                                                    cfg["leverage"], cfg["broker_min_lot"], cfg["lot_step"])]
            report = dict(ana=build_analysis(R), meta=meta, eng=eng, stats=stats, eq=(cum, pk, at), months=months, days=days, trows=trows,
                          k_start="$%.2f" % R.capital, k_final="$%.2f" % R.final,
                          k_kind="pos" if net > 0 else "neg" if net < 0 else None,
                          k_dd="-%.1f%%" % R.st["dd_pct"],
                          k_sub="Net %+.2f$  =  %+.1f%%   |   max drawdown -%.2f$   |   %d positions closed" % (
                              net, (net * 100.0 / R.capital) if R.capital else 0, R.st["dd"], len(R.trades)))
            warn = []
            if ws - first < 14 * 86400:
                warn.append("Less than 14 days of data before the window start. The robot needs 250 M15 candles, "
                            "and the H4 ADX and EMAs need time to settle, so the first days may miss signals.")
            if cfg["spread_pips"] <= 0:
                warn.append("Spread is 0 - results are optimistic; enter your broker's spread in Settings.")
            if prep["tf_s"] > 60:
                warn.append("The file has %d-minute candles: trades are managed on that resolution, so stops / "
                            "trailing are less exact than with 1-minute candles." % (prep["tf_s"] // 60))
            self.q.put(("done", R, info, "\n".join(warn), first, last, report, build_headline(R)))
        except BaseException as e:
            msg = str(e) or repr(e)
            tb = "" if isinstance(e, (SystemExit, ValueError)) else "\n\n" + traceback.format_exc()
            self.q.put(("error", msg + tb))

    def poll(self):
        try:
            while True:
                self.handle(self.q.get_nowait())
        except queue.Empty:
            pass
        if self.busy:
            self.after(150, self.poll)

    def handle(self, m):
        kind = m[0]
        self.busy = False
        self.run_btn.config(state="normal")
        if kind == "error":
            self.status.set("Error.")
            messagebox.showerror("DIAMO", m[1])
        elif kind == "loaded":
            _, path, first, last, n, bad, tf = m
            self.cur_path = path
            self.first, self.last = first, last
            self.from_var.set(qb.fmt_local(first))
            self.to_var.set(qb.fmt_local(last))
            self.status.set("Loaded %d candles (%d-minute)   |   data (Tehran): %s  ->  %s   |   default window = "
                            "the whole file. Type your capital, set a range if you like, then press Run." % (
                                n, tf // 60, qb.fmt_local(first), qb.fmt_local(last)))
            if bad:
                self.warn.config(text="%d unreadable rows were skipped." % bad)
        elif kind == "done":
            _, R, info, warn, first, last, report, head = m
            self.first, self.last = first, last
            self.report = report
            self.rows = qb.trade_rows(R)
            self.status.set(info)
            self.warn.config(text=warn)
            self.big.set(head)
            self.bigl.config(foreground="#1e6b3a" if R.final >= R.capital else "#a93226")
            self.t_stat.set_rows([(stat_cells(r), "key" if is_key(r[0]) else None) for r in report["stats"]])
            self.t_eng.set_rows([(list(r), "total" if r[0] == "TOTAL" else None) for r in report["eng"]])
            self.t_ana.set_rows([(list(r), k) for r, k in report["ana"]])
            self.t_mon.set_rows([(list(r), "total" if r[0] == "TOTAL" else None) for r in report["months"]])
            self.t_day.set_rows([(list(r), "total" if r[0] == "TOTAL" else None) for r in report["days"]])
            cum, pk, at = report["eq"]
            self.chart.show(cum, pk, at, R.capital)
            self.t_sig.delete(*self.t_sig.get_children())
            for r in report["trows"]:
                self.t_sig.insert("", "end", values=r, tags=("win" if float(r[9]) > 0 else "loss",))
            self.nb.select(self.t_stat)

    def save_pdf(self):
        if not self.report:
            messagebox.showinfo("DIAMO", "Nothing to save yet. Press Run first.")
            return
        base = os.path.splitext(self.cur_path)[0] if self.cur_path else "QUAD"
        p = filedialog.asksaveasfilename(
            defaultextension=".pdf", initialdir=os.path.dirname(base) or None,
            initialfile=os.path.basename(base) + "_QUAD_report.pdf", filetypes=[("PDF", "*.pdf")])
        if not p:
            return
        try:
            build_pdf(p, dict(self.report, robot=ROBOT, with_trades=bool(self.sig_var.get())))
        except Exception:
            messagebox.showerror("DIAMO", "Could not write the PDF (is it open in another program?)\n\n"
                                 + traceback.format_exc())
            return
        if messagebox.askyesno("DIAMO", "Saved:\n%s\n\nOpen it now?" % p):
            try:
                os.startfile(p)
            except Exception:
                pass

    def save_csv(self):
        if not self.rows:
            messagebox.showinfo("DIAMO", "Nothing to save yet. Press Run first.")
            return
        base = os.path.splitext(self.cur_path)[0] if self.cur_path else "QUAD"
        p = filedialog.asksaveasfilename(
            defaultextension=".csv", initialdir=os.path.dirname(base) or None,
            initialfile=os.path.basename(base) + "_trades.csv", filetypes=[("CSV", "*.csv")])
        if not p:
            return
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            f.write(qb.TRADE_COLS + "\n")
            for r in self.rows:
                f.write(",".join(str(x) for x in r) + "\n")
        messagebox.showinfo("DIAMO", "Saved:\n%s" % p)


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    path = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None
    try:
        App(path).mainloop()
    except Exception:
        messagebox.showerror("DIAMO", traceback.format_exc())


if __name__ == "__main__":
    main()
