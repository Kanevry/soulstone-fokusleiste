//! Zero-crate native pixel prechecks for Soulstone Survivors.
//!
//! Exports C ABI probes loaded via ``ctypes.PyDLL`` (GIL held, borrowing Python
//! buffer memory without allocation or retained pointers):
//!   - ``ss_selected_card_v1``: gold highlight rail detector (replaces control_live.selected)
//!   - ``ss_menu_present_v1``: structural 3-card border/frame detector (no OCR)
//!   - ``ss_count_slots_v1``: contiguous occupied skill slot counter (0..=6)
//!   - ``ss_same_slots_dimmed_v1``: cooldown-dimming-tolerant slot identity check (0..=6)
//!   - ``ss_low_health_ratio_v1``: calibratable horizontal red/dark HP bar fill probe
//!
//! Return conventions:
//!   - ``-2``: invalid pointer or geometry (triggers Python fallback / error)
//!   - ``-1``: uncertain / None result

use std::slice;

const NUM_RAILS: usize = 6;
const RAIL_SAMPLES: usize = 46;
const SLOT_BYTES: usize = 8 * 6 * 3;
const ALL_SLOTS_BYTES: usize = 6 * SLOT_BYTES;

#[inline(always)]
unsafe fn read_rgb(pixels: &[u8], off: usize, bpp: u8) -> (u8, u8, u8) {
    if bpp == 4 {
        // BGRX
        (
            *pixels.get_unchecked(off + 2),
            *pixels.get_unchecked(off + 1),
            *pixels.get_unchecked(off),
        )
    } else {
        // RGB
        (
            *pixels.get_unchecked(off),
            *pixels.get_unchecked(off + 1),
            *pixels.get_unchecked(off + 2),
        )
    }
}

#[inline(always)]
fn is_gold(r: u8, g: u8, b: u8) -> bool {
    r > 170 && g > 120 && (r as i32 - b as i32) > 85 && (g as i32 - b as i32) > 60
}

fn validate_rails(
    data: *const u8,
    len: usize,
    stride: usize,
    bpp: u8,
    rail_x: *const u32,
    rail_y: *const u32,
    rail_w: u32,
    rail_h: u32,
) -> Option<(&'static [u8], &'static [u32], &'static [u32])> {
    if data.is_null()
        || rail_x.is_null()
        || rail_y.is_null()
        || (bpp != 3 && bpp != 4)
        || rail_w == 0
        || rail_w > 64
        || rail_h < 461
        || rail_h > 1440
        || stride == 0
        || len > 2560 * 1440 * 4
    {
        return None;
    }
    let rx = unsafe { slice::from_raw_parts(rail_x, NUM_RAILS) };
    let ry = unsafe { slice::from_raw_parts(rail_y, NUM_RAILS) };
    let bpp_usize = bpp as usize;
    let rw = rail_w as usize;
    let rh = rail_h as usize;
    for i in 0..NUM_RAILS {
        let x_end = (rx[i] as usize).checked_add(rw)?;
        let row_end = x_end.checked_mul(bpp_usize)?;
        if row_end > stride {
            return None;
        }
        let max_y = (ry[i] as usize).checked_add(rh - 1)?;
        let max_off = max_y.checked_mul(stride)?.checked_add(row_end)?;
        if max_off > len {
            return None;
        }
    }
    let pixels = unsafe { slice::from_raw_parts(data, len) };
    Some((pixels, rx, ry))
}

/// Detect which of the 3 skill cards (0, 1, 2) has the verified gold highlight rails.
/// Returns 0..=2 on unique match, -1 for None/ambiguous, -2 for invalid geometry.
///
/// # Safety
/// Caller provides readable, stable buffers for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn ss_selected_card_v1(
    data: *const u8,
    len: usize,
    stride: usize,
    bpp: u8,
    rail_x: *const u32,
    rail_y: *const u32,
    rail_w: u32,
    rail_h: u32,
) -> i32 {
    let (pixels, rx, ry) = match validate_rails(data, len, stride, bpp, rail_x, rail_y, rail_w, rail_h) {
        Some(v) => v,
        None => return -2,
    };
    let bpp_usize = bpp as usize;
    let rw = rail_w as usize;
    let mut matched: i32 = -1;

    for card in 0..3 {
        let mut side_counts = [0u32; 2];
        for side in 0..2 {
            let idx = card * 2 + side;
            let x0 = rx[idx] as usize * bpp_usize;
            let y0 = ry[idx] as usize;
            let mut count = 0u32;
            for k in 0..RAIL_SAMPLES {
                let y = y0 + 10 + k * 10;
                let mut off = y * stride + x0;
                for _ in 0..rw {
                    let (r, g, b) = read_rgb(pixels, off, bpp);
                    if is_gold(r, g, b) {
                        count += 1;
                        break;
                    }
                    off += bpp_usize;
                }
            }
            side_counts[side] = count;
        }
        let c_min = side_counts[0].min(side_counts[1]);
        let c_max = side_counts[0].max(side_counts[1]);
        if c_min >= 35 {
            if matched >= 0 {
                return -1;
            }
            matched = card as i32;
        } else if c_max > 10 {
            return -1;
        }
    }
    matched
}

/// Structural 3-card menu frame/border detector without OCR.
/// Returns 1 if menu is present, 0 if absent, -2 for invalid geometry.
///
/// # Safety
/// Caller provides readable, stable buffers for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn ss_menu_present_v1(
    data: *const u8,
    len: usize,
    stride: usize,
    bpp: u8,
    rail_x: *const u32,
    rail_y: *const u32,
    rail_w: u32,
    rail_h: u32,
) -> i32 {
    let (pixels, rx, ry) = match validate_rails(data, len, stride, bpp, rail_x, rail_y, rail_w, rail_h) {
        Some(v) => v,
        None => return -2,
    };
    let bpp_usize = bpp as usize;
    let rw = rail_w as usize;

    let mut gold_counts = [0u32; NUM_RAILS];
    let mut structured_rails: u32 = 0;

    for idx in 0..NUM_RAILS {
        let x0 = rx[idx] as usize * bpp_usize;
        let y0 = ry[idx] as usize;
        let mut gold_rows = 0u32;
        let mut framed_rows = 0u32;
        let mut coherent = 0u32;
        let mut prev_framed = false;
        let mut prev_min = 0i32;
        let mut prev_max = 0i32;

        for k in 0..RAIL_SAMPLES {
            let y = y0 + 10 + k * 10;
            let mut off = y * stride + x0;
            let mut row_min = 255i32;
            let mut row_max = 0i32;
            let mut row_gold = false;

            for _ in 0..rw {
                let (r, g, b) = read_rgb(pixels, off, bpp);
                if !row_gold && is_gold(r, g, b) {
                    row_gold = true;
                }
                let luma = ((r as u32 * 77 + g as u32 * 150 + b as u32 * 29) >> 8) as i32;
                if luma < row_min {
                    row_min = luma;
                }
                if luma > row_max {
                    row_max = luma;
                }
                off += bpp_usize;
            }
            if row_gold {
                gold_rows += 1;
            }
            let is_framed = (row_max - row_min >= 32) && (row_min <= 75);
            if is_framed {
                framed_rows += 1;
                if prev_framed
                    && (row_max - prev_max).abs() <= 18
                    && (row_min - prev_min).abs() <= 18
                {
                    coherent += 1;
                }
            }
            prev_framed = is_framed;
            prev_min = row_min;
            prev_max = row_max;
        }
        gold_counts[idx] = gold_rows;
        if framed_rows >= 30 && coherent >= 26 {
            structured_rails += 1;
        }
    }

    // Check unique gold selection match.
    let mut matched: i32 = -1;
    let mut gold_ambiguous = false;
    for card in 0..3 {
        let a = gold_counts[card * 2];
        let b = gold_counts[card * 2 + 1];
        let c_min = a.min(b);
        let c_max = a.max(b);
        if c_min >= 35 {
            if matched >= 0 {
                gold_ambiguous = true;
                break;
            }
            matched = card as i32;
        } else if c_max > 10 {
            gold_ambiguous = true;
            break;
        }
    }

    if (!gold_ambiguous && matched >= 0) || structured_rails >= 5 {
        1
    } else {
        0
    }
}

#[inline(always)]
fn l1_dist_144(a: &[u8], b: &[u8]) -> u32 {
    let mut acc = 0u32;
    for i in 0..SLOT_BYTES {
        acc += (a[i] as i32 - b[i] as i32).unsigned_abs();
    }
    acc
}

fn count_slots_slice(buf: &[u8]) -> i32 {
    if buf.len() != ALL_SLOTS_BYTES {
        return -2;
    }
    let mut count = 0usize;
    for index in 0..6 {
        let icon = &buf[index * SLOT_BYTES..(index + 1) * SLOT_BYTES];
        let mut mn = 255u32;
        let mut mx = 0u32;
        let mut sm = 0u32;
        let mut gt65 = 0u32;
        for &v in icon {
            let vu = v as u32;
            if vu < mn {
                mn = vu;
            }
            if vu > mx {
                mx = vu;
            }
            sm += vu;
            if vu > 65 {
                gt65 += 1;
            }
        }
        // Empty slot signature: RGB range 22..39, mean 28..32.
        if mn >= 22 && mx <= 39 && sm >= 28 * SLOT_BYTES as u32 && sm <= 32 * SLOT_BYTES as u32 {
            continue;
        }
        let contrast = mx - mn;
        if count != index
            || contrast < 65
            || (sm < 35 * SLOT_BYTES as u32 && contrast < 130 && (contrast < 95 || gt65 < 16))
        {
            return -1;
        }
        for other_idx in 0..count {
            let other = &buf[other_idx * SLOT_BYTES..(other_idx + 1) * SLOT_BYTES];
            if l1_dist_144(icon, other) < 12 * SLOT_BYTES as u32 {
                return -1;
            }
        }
        count += 1;
    }
    count as i32
}

/// Count contiguous occupied skill slots (0..=6). Returns -1 on invalid/ambiguous, -2 on bad len.
///
/// # Safety
/// Caller provides a readable buffer of 864 bytes (6 * 8 * 6 * 3 RGB).
#[no_mangle]
pub unsafe extern "C" fn ss_count_slots_v1(icons: *const u8, len: usize) -> i32 {
    if icons.is_null() || len != ALL_SLOTS_BYTES {
        return -2;
    }
    let buf = slice::from_raw_parts(icons, len);
    count_slots_slice(buf)
}

fn prepare_normalized(
    buf: &[u8],
    count: usize,
    out_norm: &mut [[u8; SLOT_BYTES]; 6],
    out_peaks: &mut [u32; 6],
) -> bool {
    for i in 0..count {
        let icon = &buf[i * SLOT_BYTES..(i + 1) * SLOT_BYTES];
        let mut peak = 0u32;
        for &v in icon {
            if (v as u32) > peak {
                peak = v as u32;
            }
        }
        if peak < 65 {
            return false;
        }
        out_peaks[i] = peak;
        let half = peak / 2;
        {
            let dst = &mut out_norm[i];
            for j in 0..SLOT_BYTES {
                let scaled = (icon[j] as u32 * 255 + half) / peak;
                dst[j] = if scaled > 255 { 255 } else { scaled as u8 };
            }
        }
        // Spatial non-uniformity: at least one RGB channel has sorted[44] - sorted[3] >= 32.
        let mut has_texture = false;
        for ch in 0..3 {
            let mut vals = [0u8; 48];
            for p in 0..48 {
                vals[p] = out_norm[i][p * 3 + ch];
            }
            vals.sort_unstable();
            if vals[44] - vals[3] >= 32 {
                has_texture = true;
                break;
            }
        }
        if !has_texture {
            return false;
        }
        // Distinctness against earlier normalized occupied icons.
        for prev in 0..i {
            let mut dist_sq = 0u64;
            for j in 0..SLOT_BYTES {
                let d = out_norm[i][j] as i32 - out_norm[prev][j] as i32;
                dist_sq += (d * d) as u64;
            }
            if dist_sq <= (SLOT_BYTES as u64) * 12 * 12 {
                return false;
            }
        }
    }
    true
}

/// Compare two 6-slot bars under cooldown dimming, supporting count in 0..=6.
/// Returns 1 if same, 0 if different/invalid, -2 for bad pointer/length.
///
/// # Safety
/// Caller provides readable buffers of 864 bytes each.
#[no_mangle]
pub unsafe extern "C" fn ss_same_slots_dimmed_v1(
    ref_icons: *const u8,
    cur_icons: *const u8,
    len: usize,
) -> i32 {
    if ref_icons.is_null() || cur_icons.is_null() || len != ALL_SLOTS_BYTES {
        return -2;
    }
    let a = slice::from_raw_parts(ref_icons, len);
    let b = slice::from_raw_parts(cur_icons, len);

    let ref_count = count_slots_slice(a);
    if ref_count < 0 {
        return 0;
    }
    let n = ref_count as usize;

    let mut ref_norm = [[0u8; SLOT_BYTES]; 6];
    let mut ref_peaks = [0u32; 6];
    if !prepare_normalized(a, n, &mut ref_norm, &mut ref_peaks) {
        return 0;
    }

    if a == b {
        return 1;
    }

    let cur_count = count_slots_slice(b);
    if cur_count != ref_count {
        return 0;
    }
    let mut cur_norm = [[0u8; SLOT_BYTES]; 6];
    let mut cur_peaks = [0u32; 6];
    if !prepare_normalized(b, n, &mut cur_norm, &mut cur_peaks) {
        return 0;
    }

    for i in 0..n {
        let lo = ref_peaks[i].min(cur_peaks[i]);
        let hi = ref_peaks[i].max(cur_peaks[i]);
        if hi > 2 * lo {
            return 0;
        }
        let mut dist_sq = 0u64;
        for j in 0..SLOT_BYTES {
            let diff = (ref_norm[i][j] as i32 - cur_norm[i][j] as i32).unsigned_abs();
            if diff > 16 {
                return 0;
            }
            dist_sq += (diff * diff) as u64;
        }
        if dist_sq > (SLOT_BYTES as u64) * 4 * 4 {
            return 0;
        }
    }

    for i in n..6 {
        let ra = &a[i * SLOT_BYTES..(i + 1) * SLOT_BYTES];
        let rb = &b[i * SLOT_BYTES..(i + 1) * SLOT_BYTES];
        if l1_dist_144(ra, rb) >= 10 * SLOT_BYTES as u32 {
            return 0;
        }
    }
    1
}

/// Measure horizontal red/dark HP bar fill across two rows.
/// Returns ``fill_0 + fill_1`` in ``0..=2*count_x`` (divide by ``2.0 * count_x`` for ratio),
/// -1 if HP bar is obscured/ambiguous, -2 for invalid geometry.
///
/// # Safety
/// Caller provides readable, stable pixel buffer for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn ss_low_health_ratio_v1(
    data: *const u8,
    len: usize,
    stride: usize,
    bpp: u8,
    x0: u32,
    y0: u32,
    y1: u32,
    step_x: u32,
    count_x: u32,
    red_min: u8,
    gb_max: u8,
    dark_max: u8,
) -> i32 {
    if data.is_null()
        || (bpp != 3 && bpp != 4)
        || stride == 0
        || step_x == 0
        || count_x < 4
        || count_x > 512
        || len > 2560 * 1440 * 4
    {
        return -2;
    }
    let bpp_u = bpp as usize;
    let last_x = match (x0 as usize).checked_add((count_x as usize - 1).checked_mul(step_x as usize).unwrap_or(usize::MAX)) {
        Some(v) => v,
        None => return -2,
    };
    let row_end = match (last_x + 1).checked_mul(bpp_u) {
        Some(v) if v <= stride => v,
        _ => return -2,
    };
    let max_y = (y0.max(y1)) as usize;
    match max_y.checked_mul(stride).and_then(|v| v.checked_add(row_end)) {
        Some(v) if v <= len => {}
        _ => return -2,
    }

    let pixels = slice::from_raw_parts(data, len);
    let n = count_x as usize;
    let mut fills = [0i32; 2];

    for (ri, &y) in [y0 as usize, y1 as usize].iter().enumerate() {
        let base = y * stride;
        let mut red_flags = [false; 512];
        let mut dark_flags = [false; 512];
        let mut red_count = 0usize;
        let mut last_red: i32 = -1;

        for j in 0..n {
            let x = x0 as usize + j * step_x as usize;
            let (r, g, b) = read_rgb(pixels, base + x * bpp_u, bpp);
            let is_red = r > red_min && g < gb_max && b < gb_max;
            let is_dark = !is_red && r <= dark_max && g <= dark_max && b <= dark_max;
            red_flags[j] = is_red;
            dark_flags[j] = is_dark;
            if is_red {
                red_count += 1;
                last_red = j as i32;
            }
        }

        if red_count == 0 {
            let mut non_dark = 0usize;
            for j in 0..n {
                if !dark_flags[j] {
                    non_dark += 1;
                }
            }
            if non_dark > 2 {
                return -1;
            }
            fills[ri] = 0;
        } else {
            let lr = last_red as usize;
            if lr >= 2 && !red_flags[0] && !red_flags[1] {
                return -1;
            }
            let mut non_red_before = 0usize;
            for j in 0..=lr {
                if !red_flags[j] {
                    non_red_before += 1;
                }
            }
            let mut non_dark_after = 0usize;
            if lr + 2 < n {
                for j in (lr + 2)..n {
                    if !dark_flags[j] {
                        non_dark_after += 1;
                    }
                }
            }
            if non_red_before > 2 || non_dark_after > 2 {
                return -1;
            }
            fills[ri] = (lr + 1) as i32;
        }
    }

    if (fills[0] - fills[1]).abs() > 3 {
        return -1;
    }
    fills[0] + fills[1]
}
