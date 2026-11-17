# XPS reference data

## `core_levels_elam2002.csv`

Core-level binding energies (eV) of every level of Li (Z = 3) to U (Z = 92), used only to **label survey peaks** with the nearest
tabulated element and level (`core/xps/identify.py`). They are never used for calibration, fitting or quantification, and no
chemical-state energy comes from them.

* **Source:** the `xray_levels` table of XrayDB (database version 10.0, Python module 4.6.1, <https://github.com/xraypy/XrayDB>),
  column `absorption_edge`, which the XrayDB schema describes as "binding energy for level (eV)". XrayDB states that its edge
  energies come from:
  W. T. Elam, B. D. Ravel and J. R. Sieber, *A new atomic database for x-ray spectroscopic calculations*,
  Radiation Physics and Chemistry **63**(2), 121–128 (2002), <https://dx.doi.org/10.1016/S0969-806X(01)00227-4>.
* **Licence:** XrayDB places its database files and data sources in the public domain (Creative Commons CC0 1.0 Universal); only
  its Python code is MIT-licensed, and no code is copied here. (Read on <https://xraypy.github.io/XrayDB/installation.html>, 2026-11-16.)
* **Extraction:** the table was read from the `xraydb.sqlite` of the published package in a throwaway environment (XrayDB is not a
  dependency of Kabal) and written unchanged, with an `orbital` column added from the IUPAC level name (K = 1s, L1 = 2s, L2 = 2p1/2,
  L3 = 2p3/2, M4 = 3d3/2, …). No value was typed by hand.
* **Not stated by the source:** the XrayDB documentation names neither the original compilation behind these energies nor their
  zero (Fermi level or vacuum). They are X-ray absorption-edge energies of the elements, so a measured XPS peak of a compound can
  sit several eV away (chemical shift, charging, reference). Labels are therefore "nearest tabulated level", shown with the distance.

For chemical states, the user's own library (line, name, binding energy, source) and the NIST X-ray Photoelectron Spectroscopy
Database (SRD 20, <https://srdata.nist.gov/xps/>, DOI 10.18434/T4T88K) are used; no chemical-state energy is built in.

## Auger lines: no table shipped

Asked for on 2026-11-17: label Auger peaks only from a published, citable Auger kinetic-energy table available offline. None could
be included: XrayDB has no Auger table; the NIST XPS Database (SRD 20) holds Auger energies but as an online service with no
downloadable file whose licence could be checked; a Mendeley dataset of K-MM transition energies (DOI 10.17632/m36ync4yjs, its
licence not shown in the search result) covers only K-MM lines of Z ≥ 18, whose K shells Al Kα cannot ionise for these elements;
the classic compilations (e.g. Chen, Crasemann and Mark 1979) are copyrighted journal tables. So a survey peak above 900 eV binding
energy that no narrow region explains is labelled "Auger?" with its kinetic energy (1486.6 eV − BE for Al Kα), never with a line.
