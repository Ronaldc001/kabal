# `tests/data/xps/ronal_01_101.vms`: inspection (2026-11-22)

Read-only inspection, no reader written. Every value below was read from the file in this session with two scratch scripts
(a line-by-line scan of non-numeric lines, and per-block statistics with numpy).

## File

- 147,965,095 bytes, 29,702,938 lines, Latin-1 readable text, ends with `end of experiment`.
- VAMAS header lines 1–5:
  - `VAMAS Surface Chemical Analysis Standard Data Transfer Format 1988 May 4`
  - `PHI` (institution)
  - `GENESIS` (instrument model)
  - `Not Specified` (operator)
  - `FILE:Ronal_01_101.pho;BATCH:RC_01;DESC:Ronal_01;` (experiment id)
- Line 6 is `217`: the number of comment lines. They hold a full PHI `SOFH … EOFH` header (lines 7–223).
- Experiment mode `MAPSV` and scan mode `MAPPING` (lines 224–225).

## PHI header (selected lines, verbatim)

| Field | Value |
|---|---|
| FileType | `PHOTO` |
| AcqFilename | `C:\Datafiles\RCost\RC_01\Ronal_01_101.pho` |
| FileDate / AcqFileDate | `2026 11 6` |
| ExperimentID | `RC_01` |
| SoftwareVersion | `SS 3.5.2.2` |
| EnergyReference | `none 0.0` |
| AnalyserWorkFcn | `4.382 eV` |
| XraySource | `Al 1486.6 mono` |
| XrayPower / XrayBeamDiameter | `25.00 W` / `100.0 um` |
| AnalyserMode | `FRR`, followed by `*** XPS FRR adjusted to XPS FAT ***` |
| PhotoZoomMode | `Low Magnification` |
| PhotoSizeInPixel / NoMapPixelsXY | `2729 2721` |
| PhotoSizeInMm | `81.676 81.225` |
| SxiBindingEnergy / SxiPassEnergy | `1458.6 eV` / `376 eV` (imaging settings, not a spectrum) |
| SputterIon / SputterCurrent | `Ar+` / `0.000 uA` |
| Presputter / PresputterGun / PresputterTime | `yes` / `GCIB` / `6.00 (min)` |
| Deconvolution | `no` |

## Blocks

There are four blocks with the same layout. The only difference between them is the pixel values.

| | Block 1 | Block 2 | Block 3 | Block 4 |
|---|---|---|---|---|
| First value line | 297 | 7,425,973 | 14,851,649 | 22,277,325 |
| Values | 7,425,609 | 7,425,609 | 7,425,609 | 7,425,609 |
| Min / max | 61 / 255 | 46 / 255 | 61 / 255 | 59 / 255 |
| Mean | 175.39 | 174.35 | 175.76 | 176.22 |
| All whole numbers | yes | yes | yes | yes |

- 7,425,609 = 2729 × 2721, the photo's pixel count.
- The four blocks are not identical; their SHA-1 hashes differ.
- What each block is (for example a colour channel) is not stated in the file. I have not decided it.

Header fields of each block, verbatim:
- Block id `Not Specified`.
- Sample id `Ronal_01_101.pho:Ronal_01`.
- Date `2026 11 6`, time `0 0 0`.
- 8 comment lines: `Casa Info Follows`, `0`, `0`, `0`, `0`, `Ronal_01`, `( 0 m , 0 m , 0 m ) Angle: 0 degrees , 0 degrees PHI_AES` and `SputterRaster: 3.00 3.00 mm`.
- Technique `XPS`, source `Al`, analyser mode `FAT`, work function `4.382`.
- Species / transition label `Photo` / ` ` (blank).
- Variable `Intensity`, unit `d`, signal `pulse counting`.
- Two extra parameters: `ESCAPE DEPTH TYPE` = 0 and `SWICTH_IMAGE_DIMENSIONS` = 0 (spelt this way in the file).

Not present in any block:
- region name or element line;
- binding- or kinetic-energy axis, energy range or step;
- pass energy (only the imaging `SxiPassEnergy`);
- sweeps or dwell time.

## Processing

None was found:
- `Casa Info Follows` is followed by four `0` lines and no CasaXPS processing record.
- There are no calibration, background, fit component, quantification or RSF lines.
- `EnergyReference: none 0.0`.
- `IntensityRecal: no`, `EnergyRecal: no`, `Deconvolution: no`.

## Compared with the .spe / .pro files

- Same experiment: every `.spe` and `.pro` in `tests/data/xps` has `ExperimentID: RC_01` and `FileDesc: Ronal_01`, like this file.
- It is a different acquisition:
  - It is acquisition 101, dated 2026-11-06.
  - The spectra are acquisitions 120–172, dated 2026-11-09 to 2026-11-11.
  - Every spectrum file names `PhotoFilename: Ronal_01_103.pho`, not 101.
- No sample position is named: no `B21_…` / `B25_…` name, the stage position is all zeros, and `SpatialAreaDesc: 1` covers the whole photo.

Conclusion:
- The file is a VAMAS export of a PHI optical / SXI photo of the sample platen (`FileType: PHOTO`, 4 image blocks of 2729 × 2721 px, 81.7 × 81.2 mm).
- It holds no XPS spectrum. It is neither a copy of data Kabal already reads nor a source of regions or processing that the `.spe` files lack.
- It is not the photo the spectra point to (103).
- A VAMAS spectrum reader could not be validated on this file. That needs a VAMAS export of spectra (experiment mode `NORM`, scan mode `REGULAR`).
