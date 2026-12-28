use axum::extract::{Path, Query, State};
use axum::http::HeaderMap;
use axum::response::Response;
use axum::routing::{get, post, put};
use axum::{Json, Router};
use chrono::{DateTime, Utc};
use rakeloom_common::*;
use serde_json::{json, Value};
use sqlx::{PgPool, Postgres, Transaction};
use std::collections::HashMap;

#[derive(Clone)]
struct AppState {
    pool: PgPool,
}

#[tokio::main]
async fn main() {
    let pool = open_pool(20).await;
    let app = Router::new()
        .route("/healthz", get(healthz))
        .route("/arrivals", post(create_arrival))
        .route("/arrivals/:id", get(get_arrival))
        .route("/arrivals/:id/wagons", post(add_wagon))
        .route("/arrivals/:id/plans", post(create_plan))
        .route("/plans/:id", get(get_plan))
        .route("/plans/:id/issue", post(issue_plan))
        .route("/plans/:id/compensate", post(compensate_plan))
        .route("/plans/:id/items/:wagon_id", put(update_plan_item))
        .route("/outbox", get(list_outbox))
        .with_state(AppState { pool });
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8081").await.expect("bind arrivald");
    axum::serve(listener, app).await.expect("serve arrivald");
}

async fn healthz() -> Json<Value> {
    Json(json!({ "status": "ok", "service": "arrivald" }))
}

async fn create_arrival(State(st): State<AppState>, headers: HeaderMap, Json(body): Json<Value>) -> ApiResult<Response> {
    let idem = idem_begin("POST /arrivals", &headers, &body)?;
    let id = need_str(&body, "id")?;
    let train_no = need_str(&body, "train_no")?;
    let arrive_seq = need_i64(&body, "arrive_seq")?;
    let arrived_at = parse_ts(&need_str(&body, "arrived_at")?)?;
    let wagons = body.get("wagons").and_then(|w| w.as_array()).cloned().unwrap_or_default();
    if wagons.is_empty() {
        return Err(ApiError::bad_request("invalid_request", "wagons must be a non-empty array"));
    }
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let existing: Option<(String,)> = sqlx::query_as("SELECT id FROM arrivals WHERE id = $1")
        .bind(&id)
        .fetch_optional(&mut *tx)
        .await?;
    if existing.is_some() {
        return Err(ApiError::conflict("duplicate_arrival", "arrival id already exists"));
    }
    sqlx::query("INSERT INTO arrivals(id, train_no, arrive_seq, arrived_at) VALUES ($1, $2, $3, $4)")
        .bind(&id)
        .bind(&train_no)
        .bind(arrive_seq)
        .bind(arrived_at)
        .execute(&mut *tx)
        .await?;
    for w in &wagons {
        let wid = need_str(w, "id")?;
        let seq = need_i64(w, "seq")? as i32;
        let no_hump = w.get("no_hump").and_then(|x| x.as_bool()).unwrap_or(false);
        let length_mm = need_i64(w, "length_mm")?;
        let weight_kg = need_i64(w, "weight_kg")?;
        let dest = w.get("dest").and_then(|x| x.as_str()).unwrap_or("marshalling").to_string();
        sqlx::query("INSERT INTO wagons(id, arrival_id, seq, no_hump, length_mm, weight_kg, dest) VALUES ($1, $2, $3, $4, $5, $6, $7)")
            .bind(&wid)
            .bind(&id)
            .bind(seq)
            .bind(no_hump)
            .bind(length_mm)
            .bind(weight_kg)
            .bind(&dest)
            .execute(&mut *tx)
            .await?;
    }
    let resp = json!({ "arrival_id": &id, "wagon_count": wagons.len(), "arrive_seq": arrive_seq });
    let events = vec![("arrival.registered", id.as_str(), json!({ "arrival_id": &id, "wagon_count": wagons.len() }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 201, &resp).await?;
    Ok(ok_json(201, resp))
}

async fn add_wagon(State(st): State<AppState>, headers: HeaderMap, Path(arrival_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /arrivals/{}/wagons", arrival_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let wid = need_str(&body, "id")?;
    let seq = need_i64(&body, "seq")? as i32;
    let no_hump = body.get("no_hump").and_then(|x| x.as_bool()).unwrap_or(false);
    let length_mm = need_i64(&body, "length_mm")?;
    let weight_kg = need_i64(&body, "weight_kg")?;
    let dest = body.get("dest").and_then(|x| x.as_str()).unwrap_or("marshalling").to_string();
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let arrival: Option<(String,)> = sqlx::query_as("SELECT id FROM arrivals WHERE id = $1 FOR UPDATE")
        .bind(&arrival_id)
        .fetch_optional(&mut *tx)
        .await?;
    if arrival.is_none() {
        return Err(ApiError::not_found("arrival_not_found", "arrival does not exist"));
    }
    let dup: Option<(String,)> = sqlx::query_as("SELECT id FROM wagons WHERE id = $1")
        .bind(&wid)
        .fetch_optional(&mut *tx)
        .await?;
    if dup.is_some() {
        return Err(ApiError::conflict("duplicate_wagon", "wagon id already exists"));
    }
    sqlx::query("INSERT INTO wagons(id, arrival_id, seq, no_hump, length_mm, weight_kg, dest) VALUES ($1, $2, $3, $4, $5, $6, $7)")
        .bind(&wid)
        .bind(&arrival_id)
        .bind(seq)
        .bind(no_hump)
        .bind(length_mm)
        .bind(weight_kg)
        .bind(&dest)
        .execute(&mut *tx)
        .await?;
    let resp = json!({ "arrival_id": &arrival_id, "wagon_id": &wid, "seq": seq, "no_hump": no_hump });
    let events = vec![("wagon.registered", wid.as_str(), json!({ "arrival_id": &arrival_id, "wagon_id": &wid }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 201, &resp).await?;
    Ok(ok_json(201, resp))
}

fn plan_mode(no_hump: bool, requested: Option<&str>) -> ApiResult<String> {
    if no_hump {
        if let Some(m) = requested {
            if m != "push" {
                return Err(ApiError::unprocessable(
                    "no_hump_push_required",
                    "no_hump wagons must be routed by push, not hump",
                ));
            }
        }
        return Ok("push".to_string());
    }
    match requested {
        Some("push") => Ok("push".to_string()),
        Some("hump") | None => Ok("hump".to_string()),
        Some(_) => Err(ApiError::bad_request("invalid_mode", "mode must be hump or push")),
    }
}

async fn check_arrival_order(
    tx: &mut Transaction<'_, Postgres>,
    hump_id: &str,
    arrive_seq: i64,
    run_second: DateTime<Utc>,
) -> ApiResult<()> {
    let violation: Option<(String,)> = sqlx::query_as(
        "SELECT p.arrival_id FROM hump_runs r JOIN hump_plans p ON p.id = r.plan_id JOIN arrivals a ON a.id = p.arrival_id \
         WHERE r.hump_id = $1 AND p.status = 'issued' AND ((a.arrive_seq < $2 AND r.run_second > $3) OR (a.arrive_seq > $2 AND r.run_second < $3)) LIMIT 1",
    )
    .bind(hump_id)
    .bind(arrive_seq)
    .bind(run_second)
    .fetch_optional(&mut **tx)
    .await?;
    if violation.is_some() {
        return Err(ApiError::conflict(
            "arrival_order_violation",
            "an earlier arrival already holds a later hump slot on this hump",
        ));
    }
    Ok(())
}

async fn create_plan(State(st): State<AppState>, headers: HeaderMap, Path(arrival_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /arrivals/{}/plans", arrival_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let hump_id = need_str(&body, "hump_id")?;
    let plan_second_raw = parse_ts(&need_str(&body, "plan_second")?)?;
    let run_second = truncate_second(plan_second_raw);
    let assignments = body.get("assignments").and_then(|a| a.as_array()).cloned().unwrap_or_default();
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let arrival: Option<(i64,)> = sqlx::query_as("SELECT arrive_seq FROM arrivals WHERE id = $1 FOR UPDATE")
        .bind(&arrival_id)
        .fetch_optional(&mut *tx)
        .await?;
    if arrival.is_none() {
        return Err(ApiError::not_found("arrival_not_found", "arrival does not exist"));
    }
    let wagons: Vec<(String, i32, bool)> = sqlx::query_as(
        "SELECT id, seq, no_hump FROM wagons WHERE arrival_id = $1 ORDER BY seq ASC, id ASC",
    )
    .bind(&arrival_id)
    .fetch_all(&mut *tx)
    .await?;
    if wagons.is_empty() {
        return Err(ApiError::unprocessable("no_wagons", "arrival has no wagons"));
    }
    let last_slot: Option<(DateTime<Utc>,)> = sqlx::query_as(
        "SELECT r.run_second FROM hump_runs r JOIN hump_plans p ON p.id = r.plan_id WHERE p.arrival_id = $1 AND r.hump_id = $2 ORDER BY r.run_second DESC LIMIT 1",
    )
    .bind(&arrival_id)
    .bind(&hump_id)
    .fetch_optional(&mut *tx)
    .await?;
    if let Some((last,)) = last_slot {
        if run_second <= last {
            return Err(ApiError::conflict(
                "plan_slot_not_after_previous",
                "a new plan version must use a hump slot later than every earlier version",
            ));
        }
    }
    let version: i32 = sqlx::query_scalar(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM hump_plans WHERE arrival_id = $1",
    )
    .bind(&arrival_id)
    .fetch_one(&mut *tx)
    .await?;
    let plan_id = format!("{}-v{}", arrival_id, version);
    let mut items: Vec<(String, i32, String, String)> = Vec::new();
    for (wid, seq, no_hump) in &wagons {
        let requested = assignments.iter().find(|a| a.get("wagon_id").and_then(|x| x.as_str()) == Some(wid.as_str()));
        let req_mode = requested.and_then(|a| a.get("mode")).and_then(|m| m.as_str());
        let mode = plan_mode(*no_hump, req_mode)?;
        let track_id = requested
            .and_then(|a| a.get("track_id"))
            .and_then(|t| t.as_str())
            .map(|s| s.to_string())
            .unwrap_or_else(|| "T1".to_string());
        items.push((wid.clone(), *seq, mode, track_id));
    }
    let mut canonical = String::new();
    for (wid, seq, mode, track) in &items {
        canonical.push_str(&format!("{}|{}|{}|{}\n", wid, seq, mode, track));
    }
    let plan_hash = sha256_hex(&canonical);
    sqlx::query("INSERT INTO hump_plans(id, arrival_id, hump_id, version, status, plan_hash) VALUES ($1, $2, $3, $4, 'draft', $5)")
        .bind(&plan_id)
        .bind(&arrival_id)
        .bind(&hump_id)
        .bind(version)
        .bind(&plan_hash)
        .execute(&mut *tx)
        .await?;
    sqlx::query("INSERT INTO hump_runs(hump_id, arrival_id, plan_id, run_second) VALUES ($1, $2, $3, $4)")
        .bind(&hump_id)
        .bind(&arrival_id)
        .bind(&plan_id)
        .bind(run_second)
        .execute(&mut *tx)
        .await?;
    for (wid, seq, mode, track) in &items {
        sqlx::query("INSERT INTO hump_plan_items(plan_id, wagon_id, seq, mode, track_id) VALUES ($1, $2, $3, $4, $5)")
            .bind(&plan_id)
            .bind(wid)
            .bind(seq)
            .bind(mode)
            .bind(track)
            .execute(&mut *tx)
            .await?;
    }
    let item_values: Vec<Value> = items
        .iter()
        .map(|(w, s, m, t)| json!({ "wagon_id": w, "seq": s, "mode": m, "track_id": t }))
        .collect();
    let resp = json!({
        "plan_id": &plan_id,
        "arrival_id": &arrival_id,
        "hump_id": &hump_id,
        "version": version,
        "status": "draft",
        "plan_hash": &plan_hash,
        "run_second": run_second,
        "items": item_values,
    });
    let events = vec![("plan.drafted", plan_id.as_str(), json!({ "plan_id": &plan_id, "arrival_id": &arrival_id, "version": version }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 201, &resp).await?;
    Ok(ok_json(201, resp))
}

async fn issue_plan(State(st): State<AppState>, headers: HeaderMap, Path(plan_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /plans/{}/issue", plan_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let plan: Option<(String, String, i32, String, DateTime<Utc>)> = sqlx::query_as(
        "SELECT p.arrival_id, p.hump_id, p.version, p.status, r.run_second FROM hump_plans p JOIN hump_runs r ON r.plan_id = p.id WHERE p.id = $1 FOR UPDATE OF p",
    )
    .bind(&plan_id)
    .fetch_optional(&mut *tx)
    .await?;
    let (arrival_id, hump_id, version, status, run_second) =
        plan.ok_or_else(|| ApiError::not_found("plan_not_found", "plan does not exist"))?;
    if status != "draft" {
        return Err(ApiError::conflict("plan_immutable", "only draft plans can be issued"));
    }
    let arrive_seq: i64 = sqlx::query_scalar("SELECT arrive_seq FROM arrivals WHERE id = $1")
        .bind(&arrival_id)
        .fetch_one(&mut *tx)
        .await?;
    check_arrival_order(&mut tx, &hump_id, arrive_seq, run_second).await?;
    let missing: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM wagons w WHERE w.arrival_id = $1 AND NOT EXISTS (SELECT 1 FROM hump_plan_items i WHERE i.plan_id = $2 AND i.wagon_id = w.id)",
    )
    .bind(&arrival_id)
    .bind(&plan_id)
    .fetch_one(&mut *tx)
    .await?;
    if missing > 0 {
        return Err(ApiError::conflict(
            "plan_stale",
            "plan does not cover every wagon currently registered for the arrival",
        ));
    }
    let issued_at = Utc::now();
    sqlx::query("UPDATE hump_plans SET status = 'issued', issued_at = $2 WHERE id = $1")
        .bind(&plan_id)
        .bind(issued_at)
        .execute(&mut *tx)
        .await?;
    let plan_hash: String = sqlx::query_scalar("SELECT plan_hash FROM hump_plans WHERE id = $1")
        .bind(&plan_id)
        .fetch_one(&mut *tx)
        .await?;
    let resp = json!({
        "plan_id": &plan_id,
        "status": "issued",
        "issued_at": issued_at,
        "plan_hash": &plan_hash,
        "arrival_id": &arrival_id,
    });
    let events = vec![("plan.issued", plan_id.as_str(), json!({ "plan_id": &plan_id, "arrival_id": &arrival_id, "version": version, "run_second": run_second }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn compensate_plan(State(st): State<AppState>, headers: HeaderMap, Path(plan_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /plans/{}/compensate", plan_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let wagon_id = need_str(&body, "wagon_id")?;
    let action = need_str(&body, "action")?;
    let reason = need_str(&body, "reason")?;
    let to_track = body.get("to_track_id").and_then(|x| x.as_str()).map(|s| s.to_string());
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let plan: Option<(String,)> = sqlx::query_as("SELECT status FROM hump_plans WHERE id = $1 FOR UPDATE")
        .bind(&plan_id)
        .fetch_optional(&mut *tx)
        .await?;
    let status = plan
        .map(|r| r.0)
        .ok_or_else(|| ApiError::not_found("plan_not_found", "plan does not exist"))?;
    if status != "issued" {
        return Err(ApiError::conflict("plan_not_issued", "compensation applies to issued plans only"));
    }
    let item: Option<(String,)> = sqlx::query_as("SELECT wagon_id FROM hump_plan_items WHERE plan_id = $1 AND wagon_id = $2")
        .bind(&plan_id)
        .bind(&wagon_id)
        .fetch_optional(&mut *tx)
        .await?;
    if item.is_none() {
        return Err(ApiError::not_found("plan_item_not_found", "wagon is not part of this plan"));
    }
    let inserted: (i64,) = sqlx::query_as(
        "INSERT INTO plan_compensations(plan_id, wagon_id, action, to_track_id, reason) VALUES ($1, $2, $3, $4, $5) RETURNING id",
    )
    .bind(&plan_id)
    .bind(&wagon_id)
    .bind(&action)
    .bind(&to_track)
    .bind(&reason)
    .fetch_one(&mut *tx)
    .await?;
    // The issued plan row and its items stay untouched; the correction lives in plan_compensations.
    let resp = json!({
        "compensation_id": inserted.0,
        "plan_id": &plan_id,
        "wagon_id": &wagon_id,
        "action": &action,
        "to_track_id": &to_track,
        "reason": &reason,
    });
    let events = vec![("plan.compensated", plan_id.as_str(), json!({ "plan_id": &plan_id, "wagon_id": &wagon_id, "action": &action }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 201, &resp).await?;
    Ok(ok_json(201, resp))
}

async fn update_plan_item(State(st): State<AppState>, headers: HeaderMap, Path((plan_id, wagon_id)): Path<(String, String)>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("PUT /plans/{}/items/{}", plan_id, wagon_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let plan: Option<(String, String)> = sqlx::query_as("SELECT status, arrival_id FROM hump_plans WHERE id = $1 FOR UPDATE")
        .bind(&plan_id)
        .fetch_optional(&mut *tx)
        .await?;
    let (status, arrival_id) = plan.ok_or_else(|| ApiError::not_found("plan_not_found", "plan does not exist"))?;
    if status != "draft" {
        return Err(ApiError::conflict("plan_immutable", "issued plans cannot be modified; record a compensation instead"));
    }
    let item: Option<(String, String)> = sqlx::query_as("SELECT mode, track_id FROM hump_plan_items WHERE plan_id = $1 AND wagon_id = $2")
        .bind(&plan_id)
        .bind(&wagon_id)
        .fetch_optional(&mut *tx)
        .await?;
    let (old_mode, old_track) = item.ok_or_else(|| ApiError::not_found("plan_item_not_found", "wagon is not part of this plan"))?;
    let no_hump: bool = sqlx::query_scalar("SELECT no_hump FROM wagons WHERE id = $1")
        .bind(&wagon_id)
        .fetch_one(&mut *tx)
        .await?;
    let requested_mode = body.get("mode").and_then(|m| m.as_str());
    let new_mode = if requested_mode.is_some() { plan_mode(no_hump, requested_mode)? } else { old_mode.clone() };
    let new_track = body.get("track_id").and_then(|t| t.as_str()).map(|s| s.to_string()).unwrap_or(old_track.clone());
    sqlx::query("UPDATE hump_plan_items SET mode = $3, track_id = $4 WHERE plan_id = $1 AND wagon_id = $2")
        .bind(&plan_id)
        .bind(&wagon_id)
        .bind(&new_mode)
        .bind(&new_track)
        .execute(&mut *tx)
        .await?;
    let all: Vec<(String, i32, String, String)> = sqlx::query_as("SELECT wagon_id, seq, mode, track_id FROM hump_plan_items WHERE plan_id = $1 ORDER BY seq ASC, wagon_id ASC")
        .bind(&plan_id)
        .fetch_all(&mut *tx)
        .await?;
    let mut canonical = String::new();
    for (w, s, m, t) in &all {
        canonical.push_str(&format!("{}|{}|{}|{}\n", w, s, m, t));
    }
    let plan_hash = sha256_hex(&canonical);
    sqlx::query("UPDATE hump_plans SET plan_hash = $2 WHERE id = $1")
        .bind(&plan_id)
        .bind(&plan_hash)
        .execute(&mut *tx)
        .await?;
    let resp = json!({ "plan_id": &plan_id, "arrival_id": &arrival_id, "wagon_id": &wagon_id, "mode": &new_mode, "track_id": &new_track, "plan_hash": &plan_hash });
    let events = vec![("plan.item_updated", plan_id.as_str(), json!({ "plan_id": &plan_id, "wagon_id": &wagon_id }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn get_arrival(State(st): State<AppState>, Path(arrival_id): Path<String>) -> ApiResult<Json<Value>> {
    let arrival: Option<(String, String, i64, DateTime<Utc>, String)> = sqlx::query_as(
        "SELECT id, train_no, arrive_seq, arrived_at, status FROM arrivals WHERE id = $1",
    )
    .bind(&arrival_id)
    .fetch_optional(&st.pool)
    .await?;
    let (id, train_no, arrive_seq, arrived_at, status) =
        arrival.ok_or_else(|| ApiError::not_found("arrival_not_found", "arrival does not exist"))?;
    let wagons: Vec<(String, i32, bool, i64, i64, String)> = sqlx::query_as(
        "SELECT id, seq, no_hump, length_mm, weight_kg, dest FROM wagons WHERE arrival_id = $1 ORDER BY seq ASC, id ASC",
    )
    .bind(&arrival_id)
    .fetch_all(&st.pool)
    .await?;
    let plans: Vec<(String, String, i32, String, Option<String>, Option<DateTime<Utc>>, DateTime<Utc>, i32)> = sqlx::query_as(
        "SELECT p.id, p.hump_id, p.version, p.status, p.plan_hash, p.issued_at, r.run_second, (SELECT COUNT(*)::int FROM hump_plan_items i WHERE i.plan_id = p.id) FROM hump_plans p JOIN hump_runs r ON r.plan_id = p.id WHERE p.arrival_id = $1 ORDER BY p.version ASC",
    )
    .bind(&arrival_id)
    .fetch_all(&st.pool)
    .await?;
    let wagon_values: Vec<Value> = wagons
        .iter()
        .map(|(w, s, nh, l, wt, d)| json!({ "id": w, "seq": s, "no_hump": nh, "length_mm": l, "weight_kg": wt, "dest": d }))
        .collect();
    let plan_values: Vec<Value> = plans
        .iter()
        .map(|(pid, h, v, s, hash, issued, run, count)| {
            json!({ "plan_id": pid, "hump_id": h, "version": v, "status": s, "plan_hash": hash, "issued_at": issued, "run_second": run, "item_count": count })
        })
        .collect();
    Ok(Json(json!({
        "id": id,
        "train_no": train_no,
        "arrive_seq": arrive_seq,
        "arrived_at": arrived_at,
        "status": status,
        "wagons": wagon_values,
        "plans": plan_values,
    })))
}

async fn get_plan(State(st): State<AppState>, Path(plan_id): Path<String>) -> ApiResult<Json<Value>> {
    let plan: Option<(String, String, String, i32, String, Option<String>, Option<DateTime<Utc>>)> = sqlx::query_as(
        "SELECT id, arrival_id, hump_id, version, status, plan_hash, issued_at FROM hump_plans WHERE id = $1",
    )
    .bind(&plan_id)
    .fetch_optional(&st.pool)
    .await?;
    let (id, arrival_id, hump_id, version, status, plan_hash, issued_at) =
        plan.ok_or_else(|| ApiError::not_found("plan_not_found", "plan does not exist"))?;
    let run: Option<(DateTime<Utc>,)> = sqlx::query_as("SELECT run_second FROM hump_runs WHERE plan_id = $1")
        .bind(&plan_id)
        .fetch_optional(&st.pool)
        .await?;
    let items: Vec<(String, i32, String, String)> = sqlx::query_as(
        "SELECT wagon_id, seq, mode, track_id FROM hump_plan_items WHERE plan_id = $1 ORDER BY seq ASC, wagon_id ASC",
    )
    .bind(&plan_id)
    .fetch_all(&st.pool)
    .await?;
    let compensations: Vec<(i64, String, String, Option<String>, String, DateTime<Utc>)> = sqlx::query_as(
        "SELECT id, wagon_id, action, to_track_id, reason, created_at FROM plan_compensations WHERE plan_id = $1 ORDER BY id ASC",
    )
    .bind(&plan_id)
    .fetch_all(&st.pool)
    .await?;
    let item_values: Vec<Value> = items
        .iter()
        .map(|(w, s, m, t)| json!({ "wagon_id": w, "seq": s, "mode": m, "track_id": t }))
        .collect();
    let comp_values: Vec<Value> = compensations
        .iter()
        .map(|(cid, w, a, tt, r, c)| json!({ "id": cid, "wagon_id": w, "action": a, "to_track_id": tt, "reason": r, "created_at": c }))
        .collect();
    Ok(Json(json!({
        "plan_id": id,
        "arrival_id": arrival_id,
        "hump_id": hump_id,
        "version": version,
        "status": status,
        "plan_hash": plan_hash,
        "issued_at": issued_at,
        "run_second": run.map(|r| r.0),
        "items": item_values,
        "compensations": comp_values,
    })))
}

async fn list_outbox(State(st): State<AppState>, Query(q): Query<HashMap<String, String>>) -> ApiResult<Json<Value>> {
    let limit: i64 = q.get("limit").and_then(|v| v.parse().ok()).unwrap_or(200).clamp(1, 1000);
    let after: i64 = q.get("after").and_then(|v| v.parse().ok()).unwrap_or(0);
    let rows: Vec<(i64, String, String, Value, DateTime<Utc>)> = sqlx::query_as(
        "SELECT id, topic, aggregate_id, payload, created_at FROM outbox WHERE id > $1 ORDER BY id ASC LIMIT $2",
    )
    .bind(after)
    .bind(limit)
    .fetch_all(&st.pool)
    .await?;
    let values: Vec<Value> = rows
        .iter()
        .map(|(i, t, a, p, c)| json!({ "id": i, "topic": t, "aggregate_id": a, "payload": p, "created_at": c }))
        .collect();
    Ok(Json(json!({ "events": values, "count": values.len() })))
}