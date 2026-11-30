"""W1 local layer on top of the Athena standard vocabulary (proposal, 2026-11-22).

Three kinds of rules, applied to a claim's facet label BEFORE the LLM-picked standard codes:

1. EXTENSIONS: composite or cause-specific outcomes that have no standard SNOMED concept
   (obesity-associated cancers, MALO, MAKE, MACE, cause-specific death, NMSC). Each gets a
   local concept id (OMOP convention: >= 2,000,000,000), one standard parent concept, and the
   definition each study used. Claims with the same extension concept are compared across
   studies; the per-study component lists say how comparable they really are.
2. OVERRIDES: a standard concept exists but the pilot coded the same idea inconsistently
   (hepatic decompensation went to 4 different codes in 4 studies).
3. EXCLUSIONS: negative-control outcomes are bias checks, not effects to synthesize.

Plus MORPH_REMAP: SNOMED "morphologic abnormality" codes picked for a disease are replaced by the
disorder concept (only disorders sit in the condition hierarchy used for roll-up).

Definitions marked "check" need the user's clinical sign-off.
"""
import re

EXT_BASE = 2_000_000_000

EXTENSIONS = [
    {
        "id": EXT_BASE + 1, "key": "OAC", "name": "Obesity-associated cancers (composite)",
        "parent": ("SNOMED", "363346000", "Malignant neoplastic disease"),
        "facets": ("outcome",),
        "patterns": [r"obesity[- ]?(associated|related)\s+cancer", r"adiposity[- ]related\s+cancer",
                     r"\bORCs?\b", r"\bOACs?\b"],
        "not_patterns": [r"site[- ]specific"],
        "definition": "First diagnosis of any cancer from the study's obesity-associated list. Reference list: "
                      "IARC 2016, 13 sites (oesophageal adenocarcinoma, gastric cardia, colorectal, liver, "
                      "gallbladder, pancreas, postmenopausal breast, corpus uteri, ovary, kidney (renal cell), "
                      "thyroid, meningioma, multiple myeloma). Lists differ by study (check).",
        "per_study": {
            "38967919": "13 IARC sites, analysed one by one (no composite HR)",
            "40599584": "13 IARC sites (ORC)",
            "40903861": "12 sites: IARC list without meningioma (composite OAC)",
            "40841345": "9 sites common in older adults: thyroid, pancreas, bladder, colorectal, lung, kidney, "
                        "breast, endometrium, prostate (lung, bladder, prostate are not IARC sites)",
            "40427123": "women only, 4 sites: breast, colorectal, endometrial, ovarian (SEER); also advanced stage",
            "41178701": "'all adiposity-related': 24 sites incl. melanoma, cervix, head and neck; "
                        "'traditional': 13 sites incl. brain, no meningioma",
            "41969188": "any OAC per the paper's reference [20]; list in the supplement",
        },
    },
    {
        "id": EXT_BASE + 2, "key": "MALO", "name": "Major adverse liver outcomes (composite)",
        "parent": ("SNOMED", "235856003", "Disease of liver"),
        "facets": ("outcome",),
        "patterns": [r"\bMALO\b", r"major adverse liver", r"composite of incident cirrhosis",
                     r"hepatic complications \(composite"],
        "not_patterns": [],
        "definition": "First of hepatic decompensation (ascites, variceal bleeding, encephalopathy, hepatorenal "
                      "syndrome, hepatic failure), liver transplantation, and usually HCC. One study adds new "
                      "cirrhosis, one leaves out HCC (check).",
        "per_study": {
            "42373761": "decompensated liver events, HCC, liver transplantation",
            "42331736": "hepatic decompensation events, liver transplantation, HCC",
            "41969188": "variceal bleeding, ascites, encephalopathy, hepatorenal/hepatopulmonary syndrome, "
                        "hepatic failure, liver transplant (no HCC)",
            "42117589": "'hepatic complications': new cirrhosis, hepatic decompensation, HCC, liver transplant "
                        "(adds cirrhosis)",
        },
    },
    {
        "id": EXT_BASE + 3, "key": "MAKE", "name": "Major adverse kidney events (composite)",
        "parent": ("SNOMED", "90708001", "Kidney disease"),
        "facets": ("outcome",),
        "patterns": [r"\bMAKEs?\b", r"major adverse kidney"],
        "not_patterns": [],
        "definition": "Usually: sustained eGFR decline (>=40-50%), kidney failure / dialysis / transplant, "
                      "kidney or all-cause death. Neither study gives the list in the main text (check).",
        "per_study": {
            "41906175": "defined in supplementary eTable 14",
            "42373761": "not defined in the main text; patients with CKD/ESKD/dialysis excluded",
        },
    },
    {
        "id": EXT_BASE + 4, "key": "MACE", "name": "Major adverse cardiovascular events (composite)",
        "parent": ("SNOMED", "49601007", "Disorder of cardiovascular system"),
        "facets": ("outcome",),
        "patterns": [r"\bMACEs?\b", r"major adverse cardi"],
        "not_patterns": [],
        "definition": "Usually 3-point MACE: myocardial infarction, stroke, cardiovascular death. The three "
                      "studies use different lists (check).",
        "per_study": {
            "38172833": "admitted stroke, coronary artery disease, heart failure",
            "41969188": "acute myocardial infarction and stroke",
            "42373761": "acute MI (STEMI/NSTEMI), cerebral infarction, nontraumatic intracranial haemorrhage",
        },
    },
    {
        "id": EXT_BASE + 5, "key": "CV_DEATH", "name": "Cardiovascular death",
        "parent": ("SNOMED", "419620001", "Death"),
        "facets": ("outcome",),
        "patterns": [r"cardiovascular (death|mortality)", r"death (from|due to) cardiovascular"],
        "not_patterns": [],
        "definition": "Death with a cardiovascular underlying cause (death registry).",
        "per_study": {"38172833": "cause of death from the national death registry"},
    },
    {
        "id": EXT_BASE + 6, "key": "LIVER_DEATH", "name": "Liver-related death",
        "parent": ("SNOMED", "419620001", "Death"),
        "facets": ("outcome",),
        "patterns": [r"liver[- ]related (death|mortality)", r"death (from|due to) liver"],
        "not_patterns": [],
        "definition": "Death due to cirrhosis, decompensation, hepatic failure or HCC.",
        "per_study": {"38172833": "death due to liver cirrhosis, decompensated cirrhosis, hepatic failure, HCC"},
    },
    {
        "id": EXT_BASE + 7, "key": "CANCER_DEATH", "name": "Cancer death",
        "parent": ("SNOMED", "419620001", "Death"),
        "facets": ("outcome",),
        "patterns": [r"\bcancer (death|mortality)", r"death (from|due to) (cancer|malignan)"],
        "not_patterns": [],
        "definition": "Death with cancer as the underlying cause.",
        "per_study": {},
    },
    {
        "id": EXT_BASE + 8, "key": "NMSC", "name": "Non-melanoma skin cancer",
        "parent": ("SNOMED", "372130007", "Malignant neoplasm of skin"),
        "facets": ("outcome",),
        "patterns": [r"non[- ]?melanoma skin"],
        "not_patterns": [r"negative control"],
        "definition": "Basal cell and cutaneous squamous cell carcinoma (keratinocyte carcinoma); melanoma excluded.",
        "per_study": {"42521622": "NMSC as reported"},
    },
]

OVERRIDES = [
    {
        "key": "HEP_DECOMP", "facets": ("outcome",),
        "patterns": [r"hepatic decompensat", r"decompensat(ed|ion) (liver )?events?", r"^decompensation events?$"],
        "not_patterns": [r"\bMALO\b", r"major adverse liver", r"hepatocellular carcinoma (incidence )?or",
                         r"composite of incident cirrhosis"],
        "target": ("SNOMED", "716203000", "Decompensated cirrhosis of liver"),
        "note": "pilot used Hepatic failure / Decompensation / Decompensated cirrhosis in 4 studies (check)",
    },
]

NEGATIVE_CONTROL = re.compile(r"negative[- ]control", re.I)

# SNOMED morphologic-abnormality concept_id -> disorder concept_id (None = drop that code)
MORPH_REMAP = {
    37466485: 4064161,   # Cirrhosis -> Cirrhosis of liver (all uses are T2D + liver cirrhosis cohorts)
    607982: 4175485,     # Myeloproliferative neoplasm -> Myeloproliferative disorder
    37153816: 443392,    # Malignant neoplasm -> Malignant neoplastic disease
    4028543: None,       # Papillary microcarcinoma: label already has Papillary thyroid carcinoma (disorder)
    37150995: 37164293,  # Sessile serrated lesion -> Sessile serrated polyp of colon
    4101758: 4001171,    # Hepatocellular carcinoma -> Liver cell carcinoma
    4321680: 4208660,    # Cholangiocarcinoma -> Cholangiocarcinoma of biliary tract
    4149022: 4082463,    # MGUS (morph) -> Monoclonal gammopathy of uncertain significance
}

# Intervention / comparator roll-up fixes (concept_id -> concept_id it should roll up to).
# SNOMED does not place sleeve gastrectomy or RYGB under "Bariatric operative procedure"; in this
# corpus both are bariatric operations, so they compare as bariatric surgery (the type is a qualifier).
ROLLUP_EXTRA = {
    4227605: 4326683,    # Sleeve resection of stomach -> Bariatric operative procedure
    4069249: 4326683,    # Roux-en-Y gastrojejunostomy -> Bariatric operative procedure
}
# Drugs that must stay at ingredient level: ATC puts tirzepatide (A10BX16) in "Other blood glucose
# lowering drugs" together with glinides, so the class roll-up would lump them (check: keep alone, or
# group with GLP-1 RA as incretin-based therapy).
KEEP_INGREDIENT = {779705: "tirzepatide"}

_EXT = [(e, [re.compile(p, re.I) for p in e["patterns"]], [re.compile(p, re.I) for p in e["not_patterns"]])
        for e in EXTENSIONS]
_OVR = [(o, [re.compile(p, re.I) for p in o["patterns"]], [re.compile(p, re.I) for p in o["not_patterns"]])
        for o in OVERRIDES]


def classify(facet, label):
    """Return (kind, payload) for a label, or (None, None) when no local rule applies.

    kind = "negative_control" | "extension" (payload: extension dict) | "override" (payload: override dict)
    """
    lab = (label or "").strip()
    if facet == "outcome" and NEGATIVE_CONTROL.search(lab):
        return "negative_control", None
    for e, pats, nots in _EXT:
        if facet in e["facets"] and any(p.search(lab) for p in pats) and not any(n.search(lab) for n in nots):
            return "extension", e
    for o, pats, nots in _OVR:
        if facet in o["facets"] and any(p.search(lab) for p in pats) and not any(n.search(lab) for n in nots):
            return "override", o
    return None, None


EXT_BY_ID = {e["id"]: e for e in EXTENSIONS}
