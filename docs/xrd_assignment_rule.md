# XRD: which phase a peak goes to (round 1128, xrd-ux part 2)

**In plain words** (the text of the "?" next to the Phases title, `core/xrd/identify.ASSIGNMENT_RULE`):

> A phase counts as present from its own evidence: its strongest lines are found, shifted together, with sensible heights. Each peak
> then goes to the present phase whose lines, corrected for that phase's own shift, sit closest; when two present phases are about
> equally close, the peak is an overlap and is left out of the semi-quantification. A phase that is not present never takes a peak.

## The steps (`core/xrd/identify.py`, rules 6–9 of the module doc)

1. **Presence first** (unchanged from round 1123): the phase score (coverage of the k strongest reflections, coherent shift, intensity
   agreement; known phases matched first, shared lines counted 1/n) decides *Present* (score ≥ threshold, marked known present, or
   "Always count as present"). A phase that is not present but has a reflection within the tolerance of a peak is *Possible*; one with
   none is *Not found*.
2. **Each present phase's own shift**: ε = Δd/d, the median Δd/d of the phase's *unambiguous* peaks (within the tolerance of this phase
   only, among the present phases), from 2 such peaks on (`MIN_SHIFT_PEAKS`); otherwise 0 (not shown). It is estimated twice, the second
   time on the corrected positions, and moves every reflection of the phase: d → d · (1 + ε). A shift is a lattice change (Δd/d); a
   sample-height / instrument offset is a constant Δ2θ and belongs in the global **Zero shift** setting.
3. **Closest wins**: each observed peak goes to the present phase whose corrected reflection is closest, measured in units of the
   tolerance window (matching is in Q, so Cu and Mo agree).
4. **Overlap**: when two or more present phases are within the tolerance and their corrected distances differ by less than a third of
   the tolerance (`OVERLAP_FRACTION`), the peak is an **overlap**: no phase is forced; its area is left out of every phase's
   semi-quantification.
5. **Not present never steals**: a phase that is not present never takes a peak a present phase explains. A peak no present phase
   explains is **unexplained**; a possible phase within the tolerance is drawn there (with its own symbol) and named in the table
   ("B?"), but it is never assigned.

## What changed for the user

* Round 1123d drew *every* phase within the tolerance of a peak on that peak. Now a peak shows only the phase it is assigned to, the
  overlapping present phases, or (on a peak no present phase explains) the possible ones. Every candidate stays in the hover and in the
  expanded table row ("Alternatives").
* The table has one row per observed peak; Δ is the shift-corrected distance.
* Peaks that a not-present phase used to make "ambiguous" now count fully for the present phase in the semi-quantification.

## Tests

`tests/test_xrd_assignment_1128.py`: a shared peak of two present phases is an overlap and left out of the semi-quantification; a
shifted phase wins after its shift correction although another phase is nominally closer; a not-present phase never takes a peak.
