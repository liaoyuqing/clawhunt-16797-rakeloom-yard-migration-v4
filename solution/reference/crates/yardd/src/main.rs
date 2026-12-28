use axum::extract::{Path, Query, State};
use axum::http::HeaderMap;
use axum::response::Response;
use axum::routing::{get, post};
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

struct TrackUsage {
    cap_len: i64,
    cap_wt: i64,
    used_len: i64,
    used_wt: i64,
}

#[tokio::main]
async fn main() {
    let pool = open_pool(20).await;
    let app = Router::new()
        .route("/healthz", get(healthz))
        .route("/shifts", post(create_shift))
        .route("/shifts/:id", get(get_shift))
        .route("/tasks", post(create_task))
        .route("/tasks/:id", get(get_task))
        .route("/tasks/:id/start", post(start_task))
        .route("/tasks/:id/complete", post(complete_task))
        .route("/tasks/:id/cancel", post(cancel_task))
        .route("/tracks/:id", get(get_track))
        .route("/tracks/:id/place", post(place_wagon))
        .route("/tracks/:id/release", post(release_wagon))
        .route("/outbox", get(list_outbox))
        .with_state(AppState { pool });
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8082").await.expect("bind yardd");
    axum::serve(listener, app).await.expect("serve yardd");
}

async fn healthz() -> Json<Value> {
    Json(json!({ "status": "ok", "service": "yardd" }))
}

async fn create_shift(State(st): State<AppState>, headers: HeaderMap, Json(body): Json<Value>) -> ApiResult<Response> {
    let idem = idem_begin("POST /shifts", &headers, &body)?;
    let id = need_str(&body, "id")?;
    let loco_id = need_str(&body, "loco_id")?;
    let starts_at = parse_ts(&need_str(&body, "starts_at")?)?;
    let ends_at = parse_ts(&need_str(&body, "ends_at")?)?;
    if ends_at <= starts_at {
        return Err(ApiError::unprocessable("invalid_interval", "ends_at must be after starts_at"));
    }
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let loco: Option<(String,)> = sqlx::query_as("SELECT id FROM locos WHERE id = $1")
        .bind(&loco_id)
        .fetch_optional(&mut *tx)
        .await?;
    if loco.is_none() {
        return Err(ApiError::unprocessable("unknown_loco", "loco does not exist"));
    }
    check_shift_overlap(&mut tx, &loco_id, starts_at, ends_at).await?;
    sqlx::query("INSERT INTO shifts(id, loco_id, starts_at, ends_at) VALUES ($1, $2, $3, $4)")
        .bind(&id)
        .bind(&loco_id)
        .bind(starts_at)
        .bind(ends_at)
        .execute(&mut *tx)
        .await?;
    let resp = json!({ "id": &id, "loco_id": &loco_id, "starts_at": starts_at, "ends_at": ends_at });
    let events = vec![("shift.created", id.as_str(), json!({ "shift_id": &id, "loco_id": &loco_id }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 201, &resp).await?;
    Ok(ok_json(201, resp))
}

async fn check_shift_overlap(tx: &mut Transaction<'_, Postgres>, loco_id: &str, starts_at: DateTime<Utc>, ends_at: DateTime<Utc>) -> ApiResult<()> {
    let conflict: Option<(String,)> = sqlx::query_as(
        "SELECT id FROM shifts WHERE loco_id = $1 AND tstzrange(starts_at, ends_at, '[)') && tstzrange($2, $3, '[)') LIMIT 1",
    )
    .bind(loco_id)
    .bind(starts_at)
    .bind(ends_at)
    .fetch_optional(&mut **tx)
    .await?;
    if conflict.is_some() {
        return Err(ApiError::conflict("shift_overlap", "shift overlaps an existing shift of the same loco"));
    }
    Ok(())
}

async fn check_task_overlap(tx: &mut Transaction<'_, Postgres>, loco_id: &str, starts_at: DateTime<Utc>, ends_at: DateTime<Utc>) -> ApiResult<()> {
    let conflict: Option<(String,)> = sqlx::query_as(
        "SELECT id FROM shunt_tasks WHERE loco_id = $1 AND status <> 'cancelled' AND tstzrange(starts_at, ends_at, '[)') && tstzrange($2, $3, '[)') LIMIT 1",
    )
    .bind(loco_id)
    .bind(starts_at)
    .bind(ends_at)
    .fetch_optional(&mut **tx)
    .await?;
    if conflict.is_some() {
        return Err(ApiError::conflict("task_overlap", "task overlaps another non-cancelled task of the same loco"));
    }
    Ok(())
}

fn check_task_in_shift(shift_starts: DateTime<Utc>, shift_ends: DateTime<Utc>, starts_at: DateTime<Utc>, ends_at: DateTime<Utc>) -> ApiResult<()> {
    if starts_at < shift_starts || ends_at > shift_ends {
        return Err(ApiError::unprocessable("task_outside_shift", "task must lie inside its shift window"));
    }
    Ok(())
}

fn capacity_ok(used_len: i64, used_wt: i64, add_len: i64, add_wt: i64, cap_len: i64, cap_wt: i64) -> bool {
    used_len + add_len <= cap_len && used_wt + add_wt <= cap_wt
}

async fn ensure_parent_done(tx: &mut Transaction<'_, Postgres>, depends_on: Option<&str>) -> ApiResult<()> {
    if let Some(parent_id) = depends_on {
        let parent: Option<(String,)> = sqlx::query_as("SELECT status FROM shunt_tasks WHERE id = $1")
            .bind(parent_id)
            .fetch_optional(&mut **tx)
            .await?;
        match parent {
            Some((status,)) if status == "done" => {}
            _ => return Err(ApiError::conflict("dependency_not_done", "depends_on task is not done yet")),
        }
    }
    Ok(())
}

async fn ensure_no_active_dependents(tx: &mut Transaction<'_, Postgres>, task_id: &str) -> ApiResult<()> {
    let active: Option<(String,)> = sqlx::query_as(
        "SELECT id FROM shunt_tasks WHERE depends_on = $1 AND status NOT IN ('done', 'cancelled') LIMIT 1",
    )
    .bind(task_id)
    .fetch_optional(&mut **tx)
    .await?;
    if active.is_some() {
        return Err(ApiError::conflict("dependents_active", "cancel dependent tasks first"));
    }
    Ok(())
}

async fn lock_track_and_usage(tx: &mut Transaction<'_, Postgres>, track_id: &str) -> ApiResult<TrackUsage> {
    let cap: Option<(i64, i64)> = sqlx::query_as("SELECT length_mm, weight_kg FROM tracks WHERE id = $1 FOR UPDATE")
        .bind(track_id)
        .fetch_optional(&mut **tx)
        .await?;
    let (cap_len, cap_wt) = cap.ok_or_else(|| ApiError::not_found("track_not_found", "track does not exist"))?;
    let (used_len, used_wt): (i64, i64) = sqlx::query_as(
        "SELECT COALESCE(SUM(length_mm), 0)::bigint, COALESCE(SUM(weight_kg), 0)::bigint FROM track_occupancy WHERE track_id = $1 AND released_at IS NULL",
    )
    .bind(track_id)
    .fetch_one(&mut **tx)
    .await?;
    Ok(TrackUsage { cap_len, cap_wt, used_len, used_wt })
}

async fn create_task(State(st): State<AppState>, headers: HeaderMap, Json(body): Json<Value>) -> ApiResult<Response> {
    let idem = idem_begin("POST /tasks", &headers, &body)?;
    let id = need_str(&body, "id")?;
    let loco_id = need_str(&body, "loco_id")?;
    let shift_id = need_str(&body, "shift_id")?;
    let kind = need_str(&body, "kind")?;
    if !["hump", "push", "transfer"].contains(&kind.as_str()) {
        return Err(ApiError::bad_request("invalid_kind", "kind must be hump, push or transfer"));
    }
    let track_id = need_str(&body, "track_id")?;
    let starts_at = parse_ts(&need_str(&body, "starts_at")?)?;
    let ends_at = parse_ts(&need_str(&body, "ends_at")?)?;
    if ends_at <= starts_at {
        return Err(ApiError::unprocessable("invalid_interval", "ends_at must be after starts_at"));
    }
    let depends_on = body.get("depends_on").and_then(|x| x.as_str()).map(|s| s.to_string());
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let shift: Option<(String, DateTime<Utc>, DateTime<Utc>)> = sqlx::query_as("SELECT loco_id, starts_at, ends_at FROM shifts WHERE id = $1")
        .bind(&shift_id)
        .fetch_optional(&mut *tx)
        .await?;
    let (shift_loco, shift_starts, shift_ends) =
        shift.ok_or_else(|| ApiError::unprocessable("unknown_shift", "shift does not exist"))?;
    if shift_loco != loco_id {
        return Err(ApiError::unprocessable("shift_loco_mismatch", "shift belongs to another loco"));
    }
    check_task_in_shift(shift_starts, shift_ends, starts_at, ends_at)?;
    let track: Option<(String,)> = sqlx::query_as("SELECT id FROM tracks WHERE id = $1")
        .bind(&track_id)
        .fetch_optional(&mut *tx)
        .await?;
    if track.is_none() {
        return Err(ApiError::unprocessable("unknown_track", "track does not exist"));
    }
    check_task_overlap(&mut tx, &loco_id, starts_at, ends_at).await?;
    if let Some(parent_id) = depends_on.as_deref() {
        let parent: Option<(DateTime<Utc>,)> = sqlx::query_as("SELECT ends_at FROM shunt_tasks WHERE id = $1")
            .bind(parent_id)
            .fetch_optional(&mut *tx)
            .await?;
        let parent_end = parent.ok_or_else(|| ApiError::unprocessable("dependency_missing", "depends_on task does not exist"))?.0;
        if starts_at < parent_end {
            return Err(ApiError::unprocessable("dependency_time_violation", "task cannot start before its dependency ends"));
        }
    }
    sqlx::query("INSERT INTO shunt_tasks(id, loco_id, shift_id, kind, track_id, starts_at, ends_at, depends_on) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)")
        .bind(&id)
        .bind(&loco_id)
        .bind(&shift_id)
        .bind(&kind)
        .bind(&track_id)
        .bind(starts_at)
        .bind(ends_at)
        .bind(&depends_on)
        .execute(&mut *tx)
        .await?;
    let resp = json!({ "id": &id, "loco_id": &loco_id, "shift_id": &shift_id, "kind": &kind, "track_id": &track_id, "starts_at": starts_at, "ends_at": ends_at, "depends_on": &depends_on, "status": "planned" });
    let events = vec![("task.created", id.as_str(), json!({ "task_id": &id, "loco_id": &loco_id }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 201, &resp).await?;
    Ok(ok_json(201, resp))
}

async fn start_task(State(st): State<AppState>, headers: HeaderMap, Path(task_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /tasks/{}/start", task_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let task: Option<(String, Option<String>)> = sqlx::query_as("SELECT status, depends_on FROM shunt_tasks WHERE id = $1 FOR UPDATE")
        .bind(&task_id)
        .fetch_optional(&mut *tx)
        .await?;
    let (status, depends_on) = task.ok_or_else(|| ApiError::not_found("task_not_found", "task does not exist"))?;
    if status != "planned" {
        return Err(ApiError::conflict("invalid_state", "only planned tasks can be started"));
    }
    ensure_parent_done(&mut tx, depends_on.as_deref()).await?;
    sqlx::query("UPDATE shunt_tasks SET status = 'active' WHERE id = $1")
        .bind(&task_id)
        .execute(&mut *tx)
        .await?;
    let resp = json!({ "id": &task_id, "status": "active" });
    let events = vec![("task.started", task_id.as_str(), json!({ "task_id": &task_id }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn complete_task(State(st): State<AppState>, headers: HeaderMap, Path(task_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /tasks/{}/complete", task_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let task: Option<(String,)> = sqlx::query_as("SELECT status FROM shunt_tasks WHERE id = $1 FOR UPDATE")
        .bind(&task_id)
        .fetch_optional(&mut *tx)
        .await?;
    let status = task.map(|r| r.0).ok_or_else(|| ApiError::not_found("task_not_found", "task does not exist"))?;
    if status != "active" {
        return Err(ApiError::conflict("invalid_state", "only active tasks can be completed"));
    }
    sqlx::query("UPDATE shunt_tasks SET status = 'done' WHERE id = $1")
        .bind(&task_id)
        .execute(&mut *tx)
        .await?;
    let resp = json!({ "id": &task_id, "status": "done" });
    let events = vec![("task.completed", task_id.as_str(), json!({ "task_id": &task_id }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn cancel_task(State(st): State<AppState>, headers: HeaderMap, Path(task_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /tasks/{}/cancel", task_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let task: Option<(String,)> = sqlx::query_as("SELECT status FROM shunt_tasks WHERE id = $1 FOR UPDATE")
        .bind(&task_id)
        .fetch_optional(&mut *tx)
        .await?;
    let status = task.map(|r| r.0).ok_or_else(|| ApiError::not_found("task_not_found", "task does not exist"))?;
    if status == "done" || status == "cancelled" {
        return Err(ApiError::conflict("invalid_state", "finished or cancelled tasks cannot be cancelled"));
    }
    ensure_no_active_dependents(&mut tx, &task_id).await?;
    sqlx::query("UPDATE shunt_tasks SET status = 'cancelled' WHERE id = $1")
        .bind(&task_id)
        .execute(&mut *tx)
        .await?;
    let resp = json!({ "id": &task_id, "status": "cancelled" });
    let events = vec![("task.cancelled", task_id.as_str(), json!({ "task_id": &task_id }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn place_wagon(State(st): State<AppState>, headers: HeaderMap, Path(track_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /tracks/{}/place", track_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let wagon_id = need_str(&body, "wagon_id")?;
    let length_mm = need_i64(&body, "length_mm")?;
    let weight_kg = need_i64(&body, "weight_kg")?;
    if length_mm <= 0 || weight_kg <= 0 {
        return Err(ApiError::unprocessable("invalid_dimensions", "length_mm and weight_kg must be positive"));
    }
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let usage = lock_track_and_usage(&mut tx, &track_id).await?;
    let placed: Option<(String,)> = sqlx::query_as("SELECT track_id FROM track_occupancy WHERE wagon_id = $1 AND released_at IS NULL")
        .bind(&wagon_id)
        .fetch_optional(&mut *tx)
        .await?;
    if placed.is_some() {
        return Err(ApiError::conflict("wagon_already_placed", "wagon already occupies a track"));
    }
    if !capacity_ok(usage.used_len, usage.used_wt, length_mm, weight_kg, usage.cap_len, usage.cap_wt) {
        return Err(ApiError::unprocessable(
            "capacity_exceeded",
            format!(
                "track {} would exceed capacity: length {}+{} > {} mm or weight {}+{} > {} kg",
                track_id, usage.used_len, length_mm, usage.cap_len, usage.used_wt, weight_kg, usage.cap_wt
            ),
        ));
    }
    sqlx::query("INSERT INTO track_occupancy(wagon_id, track_id, length_mm, weight_kg) VALUES ($1, $2, $3, $4)")
        .bind(&wagon_id)
        .bind(&track_id)
        .bind(length_mm)
        .bind(weight_kg)
        .execute(&mut *tx)
        .await?;
    let resp = json!({
        "track_id": &track_id,
        "wagon_id": &wagon_id,
        "used_length_mm": usage.used_len + length_mm,
        "used_weight_kg": usage.used_wt + weight_kg,
        "capacity_length_mm": usage.cap_len,
        "capacity_weight_kg": usage.cap_wt,
    });
    let events = vec![("track.placed", wagon_id.as_str(), json!({ "track_id": &track_id, "wagon_id": &wagon_id, "length_mm": length_mm, "weight_kg": weight_kg }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 201, &resp).await?;
    Ok(ok_json(201, resp))
}

async fn release_wagon(State(st): State<AppState>, headers: HeaderMap, Path(track_id): Path<String>, Json(body): Json<Value>) -> ApiResult<Response> {
    let scope = format!("POST /tracks/{}/release", track_id);
    let idem = idem_begin(&scope, &headers, &body)?;
    let wagon_id = need_str(&body, "wagon_id")?;
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let released: Option<(String,)> = sqlx::query_as(
        "UPDATE track_occupancy SET released_at = now() WHERE wagon_id = $1 AND track_id = $2 AND released_at IS NULL RETURNING wagon_id",
    )
    .bind(&wagon_id)
    .bind(&track_id)
    .fetch_optional(&mut *tx)
    .await?;
    if released.is_none() {
        return Err(ApiError::not_found("occupancy_not_found", "no active occupancy for wagon on track"));
    }
    let resp = json!({ "track_id": &track_id, "wagon_id": &wagon_id, "released": true });
    let events = vec![("track.released", wagon_id.as_str(), json!({ "track_id": &track_id, "wagon_id": &wagon_id }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn get_track(State(st): State<AppState>, Path(track_id): Path<String>) -> ApiResult<Json<Value>> {
    let cap: Option<(i64, i64)> = sqlx::query_as("SELECT length_mm, weight_kg FROM tracks WHERE id = $1")
        .bind(&track_id)
        .fetch_optional(&st.pool)
        .await?;
    let (cap_len, cap_wt) = cap.ok_or_else(|| ApiError::not_found("track_not_found", "track does not exist"))?;
    let items: Vec<(String, i64, i64, DateTime<Utc>)> = sqlx::query_as(
        "SELECT wagon_id, length_mm, weight_kg, placed_at FROM track_occupancy WHERE track_id = $1 AND released_at IS NULL ORDER BY placed_at ASC, wagon_id ASC",
    )
    .bind(&track_id)
    .fetch_all(&st.pool)
    .await?;
    let used_len: i64 = items.iter().map(|i| i.1).sum();
    let used_wt: i64 = items.iter().map(|i| i.2).sum();
    let item_values: Vec<Value> = items
        .iter()
        .map(|(w, l, wt, placed)| json!({ "wagon_id": w, "length_mm": l, "weight_kg": wt, "placed_at": placed }))
        .collect();
    Ok(Json(json!({
        "id": track_id,
        "capacity_length_mm": cap_len,
        "capacity_weight_kg": cap_wt,
        "used_length_mm": used_len,
        "used_weight_kg": used_wt,
        "items": item_values,
    })))
}

async fn get_task(State(st): State<AppState>, Path(task_id): Path<String>) -> ApiResult<Json<Value>> {
    let task: Option<(String, String, String, String, String, DateTime<Utc>, DateTime<Utc>, String, Option<String>)> = sqlx::query_as(
        "SELECT id, loco_id, shift_id, kind, track_id, starts_at, ends_at, status, depends_on FROM shunt_tasks WHERE id = $1",
    )
    .bind(&task_id)
    .fetch_optional(&st.pool)
    .await?;
    let (id, loco_id, shift_id, kind, track_id, starts_at, ends_at, status, depends_on) =
        task.ok_or_else(|| ApiError::not_found("task_not_found", "task does not exist"))?;
    Ok(Json(json!({
        "id": id,
        "loco_id": loco_id,
        "shift_id": shift_id,
        "kind": kind,
        "track_id": track_id,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "status": status,
        "depends_on": depends_on,
    })))
}

async fn get_shift(State(st): State<AppState>, Path(shift_id): Path<String>) -> ApiResult<Json<Value>> {
    let shift: Option<(String, String, DateTime<Utc>, DateTime<Utc>)> = sqlx::query_as(
        "SELECT id, loco_id, starts_at, ends_at FROM shifts WHERE id = $1",
    )
    .bind(&shift_id)
    .fetch_optional(&st.pool)
    .await?;
    let (id, loco_id, starts_at, ends_at) =
        shift.ok_or_else(|| ApiError::not_found("shift_not_found", "shift does not exist"))?;
    Ok(Json(json!({ "id": id, "loco_id": loco_id, "starts_at": starts_at, "ends_at": ends_at })))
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
