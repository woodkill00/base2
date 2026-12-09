"""Fail-closed fixed visual receipt; no app config, authorization or data."""
APP_TREE = "77f02b5b1a571c56b8c3699a2ef9bdf6723fdc57"
SITE = "lead-e2e-m3-a"
A_PROFILE = "2f1e8b5eb0b67ed70538631f147f26600bea26188d5908aa551e80b3e10f7502"
LANES = ("fixture","passive","restore","negative","quiet","browser_cleanup")
PHASES = frozenset(("fixture_state","restore_strict_png","adjusted_strict_png","passive_strict_png",
                    "restore_geometry_or_axe","passive_geometry_or_axe","visual_page_cleanup",
                    "genuine_negative_control","quiet_delivery","browser_cleanup"))
CODES = frozenset(("default_320_clear","forced_original_clean","forced_discrepancy_matched",
                  "forced_pixels_identical","forced_reaudit_clear","forced_styles_restored",
                  "forced_measurement_focus_restored","forced_negative_detected"))
RESTORE_GOOD = (("default_320_clear","forced_original_clean","forced_measurement_focus_restored"),
                ("default_320_clear","forced_discrepancy_matched","forced_pixels_identical",
                 "forced_reaudit_clear","forced_styles_restored","forced_measurement_focus_restored"))
DISPOSITIONS = frozenset(("equal","encoder_only","changed_inside","changed_outside",
                         "changed_mixed","dimensions","unavailable"))
OVERLAPS = frozenset(("editing","assignment","submitted","notes","details_other","outside"))
STATE = frozenset(("layout","styles","fonts","focus","clocks"))


def guard(value,code):
    if not value:
        raise RuntimeError(code)


def profile_plan(compiled):
    """Project one server-owned exact input; B marker may only be seeded, never served."""
    guard(isinstance(compiled, dict) and compiled.get("app_tree") == APP_TREE
          and compiled.get("scope") == "isolated_profile_inputs_only"
          and compiled.get("browser_ran") is False, "profile_scope")
    rows = compiled.get("lanes")
    guard(isinstance(rows, list) and len(rows) == 3
          and all(isinstance(row, dict) for row in rows)
          and [(r.get("lane"), r.get("site")) for r in rows] ==
          [("a-on", SITE), ("b-on", "lead-e2e-m3-b"), ("a-off", SITE)], "profile_scope")
    expected = {
        "lane": "a-on", "site": SITE, "profile_digest": A_PROFILE,
        "web": {"VITE_SITE_PROFILE": SITE, "VITE_BASE2_LEAD_INBOX": "true",
                "VITE_SITE_CSRF_COOKIE": "m3_a_on_csrf"},
        "api": {"SITE_PROFILE": SITE, "BASE2_LEAD_INBOX_SITES": SITE,
                "BASE2_EMAIL_ADAPTER": "disabled", "CSRF_COOKIE_NAME": "m3_a_on_csrf",
                "SESSION_COOKIE_NAME": "m3_a_on_session"},
    }
    guard(rows[0] == expected and isinstance(compiled.get("profile_digests"), dict)
          and compiled["profile_digests"].get(SITE) == A_PROFILE, "profile_scope")
    return expected



def safe_frame(frame, ordinal):
    guard(type(frame) is dict and set(frame)=={"ordinal","png_equal","dimensions_equal",
          "decoded_changed","overflow","overlaps"} and frame["ordinal"]==ordinal,"visual_frame_shape")
    guard(all(type(frame[k]) is bool for k in ("png_equal","dimensions_equal","overflow"))
          and (frame["decoded_changed"] is None or type(frame["decoded_changed"]) is int
               and 0<=frame["decoded_changed"]<=4096)
          and type(frame["overlaps"]) is dict and set(frame["overlaps"])==OVERLAPS
          and all(type(v) is int and 0<=v<=4096 for v in frame["overlaps"].values()),
          "visual_frame_bound")
    n=frame["decoded_changed"]
    guard((n is None and not frame["dimensions_equal"] and not frame["overflow"]
           and not any(frame["overlaps"].values()))
          or (n is not None and frame["dimensions_equal"] and
              all(v<=n for v in frame["overlaps"].values())),"visual_frame_consistency")
    guard(not frame["png_equal"] or (n==0 and frame["dimensions_equal"] and not frame["overflow"]),
          "visual_frame_equal_inconsistent")


DIRECT_GROUPS = frozenset(("admitted_text","title_text","summary_text","notes_heading_text","status_notice_text",
                           "legend_text","assignment_label_text","status_label_text","editor_label_text",
                           "native_select","native_checkbox","native_editor","save_button",
                           "unattributed_interior","outside"))


def direct_scope(value, first):
    guard(type(value) is dict and value.get("scope")=="same_failed_frames_post_geometry"
          and type(value.get("status")) is str,"visual_direct_shape")
    if value["status"]=="unavailable":
        guard(set(value)=={"scope","status"},"visual_direct_unavailable_shape")
        return
    guard(set(value)=={"scope","status","decoded_changed","coarse_details_other","overlaps"} and
          value["status"]=="observed","visual_direct_status")
    guard(first["png_equal"] is False and first["dimensions_equal"] is True and first["overflow"] is False
          and first["decoded_changed"]==9 and first["overlaps"]["details_other"]==9
          and all(n==0 for k,n in first["overlaps"].items() if k!="details_other"),
          "visual_direct_strict_prior_required")
    guard(type(value["decoded_changed"]) is int and value["decoded_changed"]==9
          and type(value["coarse_details_other"]) is int and value["coarse_details_other"]==9
          and type(value["overlaps"]) is dict and set(value["overlaps"])==DIRECT_GROUPS
          and all(type(n) is int and 0<=n<=9 for n in value["overlaps"].values())
          and value["overlaps"]["outside"]==0,"visual_direct_count")


def after_scope(after):
    guard(type(after) is dict and after.get("scope")=="m3_post_failed_restore"
          and after.get("strict_still_failed") is True,"visual_post_failed_scope")
    if set(after)=={"scope","strict_still_failed","unavailable"}:
        guard(after["unavailable"] is True,"visual_post_unavailable")
        return
    guard(set(after)=={"scope","strict_still_failed","first","post","direct_fine"}
          and type(after["post"]) is list and len(after["post"])==2,"visual_post_shape")
    safe_frame(after["first"],"first")
    guard(after["first"]["png_equal"] is False,"visual_original_fail_masked")
    direct_scope(after["direct_fine"],after["first"])
    for label,step in zip(("raf1","raf2"),after["post"],strict=True):
        guard(type(step) is dict and set(step)=={"frame","state"}
              and type(step["state"]) is dict and set(step["state"])==STATE
              and all(v is None or type(v) is bool for v in step["state"].values()),"visual_state_shape")
        safe_frame(step["frame"],label)


def choose_evidence(value, lane):
    guard(type(value) is dict and set(value)=={"codes","pixels","widths","after"}
          and type(value["codes"]) is list and len(value["codes"])<=8
          and all(type(k) is str and k in CODES for k in value["codes"])
          and len(set(value["codes"]))==len(value["codes"])
          and type(value["widths"]) is list
          and value["widths"]==[1440,390,320][:len(value["widths"])]
          and type(value["pixels"]) is list and len(value["pixels"])<=2,"visual_evidence_shape")
    allowed=("passive",) if lane=="passive" else ("adjusted","restored")
    for name, pixel in zip(allowed,value["pixels"]):
        guard(type(pixel) is dict and set(pixel)=={"phase","disposition","count"}
              and pixel["phase"]==name and type(pixel["disposition"]) is str
              and pixel["disposition"] in DISPOSITIONS and type(pixel["count"]) is int
              and 0<=pixel["count"]<=8_000_000,"visual_pixel_shape")
        guard((pixel["disposition"].startswith("changed_") and pixel["count"]>0)
              or (not pixel["disposition"].startswith("changed_") and pixel["count"]==0),
              "visual_pixel_consistency")
    guard(len(value["pixels"])<=len(allowed),"visual_pixel_count")
    if value["after"] is not None:
        guard(lane=="restore" and len(value["pixels"])==2 and
              value["pixels"][-1]["disposition"]!="equal","visual_diag_without_failure")
        after_scope(value["after"])
    return value


def stage_report(raw, *, cleaned):
    guard(type(raw) is dict and set(raw)=={"scope","actual_400_percent","first_failed_phase","lanes","witness"}
          and raw["scope"]=="m3_one_a_visual_only" and raw["actual_400_percent"] is False,
          "visual_receipt_shape")
    lanes, witness, phase=raw["lanes"],raw["witness"],raw["first_failed_phase"]
    guard(type(lanes) is dict and set(lanes)==set(LANES)
          and all(type(v) is str and v in ("passed","failed","not_run") for v in lanes.values())
          and type(witness) is dict and set(witness)<=set(("passive","restore","negative")),
          "visual_lane_shape")
    good=all(v=="passed" for v in lanes.values())
    guard((phase is None and good) or (type(phase) is str and phase in PHASES and not good),
          "visual_first_phase")
    phase_lanes = {"fixture_state":("fixture",), "restore_strict_png":("restore",),
                   "adjusted_strict_png":("restore",), "passive_strict_png":("passive",),
                   "restore_geometry_or_axe":("restore",), "passive_geometry_or_axe":("passive",),
                   "visual_page_cleanup":("passive","restore"), "genuine_negative_control":("negative",),
                   "quiet_delivery":("quiet",), "browser_cleanup":("browser_cleanup",)}
    if phase is not None:
        guard(any(lanes[lane]=="failed" for lane in phase_lanes[phase]),"visual_phase_inconsistent")
    for lane in ("passive","restore"):
        guard((lane in witness)==(lanes[lane]!="not_run"),"visual_missing_evidence")
        if lane not in witness:
            continue
        ev=choose_evidence(witness[lane],lane)
        if lanes[lane]=="passed":
            guard(ev["widths"]==[1440,390,320] and ev["after"] is None
                  and all(row["disposition"]=="equal" for row in ev["pixels"]),"visual_green_evidence")
            if lane=="passive":
                guard(ev["codes"]==["default_320_clear","forced_measurement_focus_restored"]
                      and len(ev["pixels"])==1,"visual_passive_exact")
            else:
                guard(tuple(ev["codes"]) in RESTORE_GOOD and
                      len(ev["pixels"])==(0 if "forced_original_clean" in ev["codes"] else 2),
                      "visual_restore_exact")
    guard(("negative" in witness)==(lanes["negative"]!="not_run"),"visual_negative_missing")
    if "negative" in witness:
        guard(witness["negative"] in ([],["forced_negative_detected"])
              and (lanes["negative"]!="passed" or witness["negative"]==["forced_negative_detected"]),
              "visual_negative_exact")
    return {**raw,"owned_teardown":"passed" if cleaned else "failed",
            "status":"passed" if good and cleaned else "failed","full_feature_verdict":False}
