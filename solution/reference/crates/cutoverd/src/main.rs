use axum::extract::State;
use axum::http::HeaderMap;
use axum::response::Response;
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::{DateTime, Utc};
use rakeloom_common::*;
use serde_json::{json, Value};
use sqlx::PgPool;

#[derive(Clone)]
struct AppState {
    pool: PgPool,
}

#[derive(Debug, Clone)]
struct LedgerRow {
    entry_key: String,
    entry_version: i64,
    wagon_id: String,
    track_id: String,
    amount_mm: i64,
    amount_kg: i64,
}

#[tokio::main]
async fn main() {
    let pool = open_pool(10).await;
    let app = Router::new()
        .route("/healthz", get(healthz))
        .route("/cutover/replay", post(replay))
        .route("/cutover/execute", post(execute))
        .route("/cutover/status", get(status))
        .with_state(AppState { pool });
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8083").await.expect("bind cutoverd");
    axum::serve(listener, app).await.expect("serve cutoverd");
}

async fn healthz() -> Json<Value> {
    Json(json!({ "status": "ok", "service": "cutoverd" }))
}

fn legacy_rows() -> ApiResult<Vec<LedgerRow>> {
    let host = std::env::var("MYSQL_HOST").unwrap_or_else(|_| "mysql".to_string());
    let port = std::env::var("MYSQL_PORT").unwrap_or_else(|_| "3306".to_string());
    let user = std::env::var("MYSQL_USER").unwrap_or_else(|_| "legacy_ro".to_string());
    let database = std::env::var("MYSQL_DATABASE").unwrap_or_else(|_| "legacy_yard".to_string());
    let password = std::env::var("MYSQL_PASSWORD").unwrap_or_default();
    let sql = "SELECT entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg FROM legacy_ledger WHERE status = 'posted' ORDER BY entry_key ASC";
    let output = std::process::Command::new("mysql")
        .args(["-h", &host, "-P", &port, "-u", &user, "-D", &database, "-N", "-B", "--raw", "-e", sql])
        .env("MYSQL_PWD", &password)
        .output()
        .map_err(|e| ApiError::internal("legacy_query_failed", format!("cannot run mysql client: {}", e)))?;
    if !output.status.success() {
        return Err(ApiError::internal(
            "legacy_query_failed",
            format!("mysql exited with {}: {}", output.status, String::from_utf8_lossy(&output.stderr)),
        ));
    }
    let text = String::from_utf8_lossy(&output.stdout);
    let mut rows = Vec::new();
    for line in text.lines() {
        if line.trim().is_empty() {
            continue;
        }
        let cols: Vec<&str> = line.split('\t').collect();
        if cols.len() < 6 {
            return Err(ApiError::internal("legacy_parse_failed", format!("unexpected legacy row: {}", line)));
        }
        rows.push(LedgerRow {
            entry_key: cols[0].to_string(),
            entry_version: cols[1].parse().unwrap_or(0),
            wagon_id: cols[2].to_string(),
            track_id: cols[3].to_string(),
            amount_mm: cols[4].parse().unwrap_or(0),
            amount_kg: cols[5].parse().unwrap_or(0),
        });
    }
    Ok(rows)
}

fn canonical_line(r: &LedgerRow) -> String {
    format!(
        "{}|{}|{}|{}|{}|{}",
        r.entry_key, r.entry_version, r.wagon_id, r.track_id, r.amount_mm, r.amount_kg
    )
}

fn ledger_hash(rows: &[LedgerRow]) -> String {
    let lines: Vec<String> = rows.iter().map(canonical_line).collect();
    sha256_hex(&lines.join("\n"))
}

fn cutover_allowed(
    expected_hash: &str,
    legacy_hash: &str,
    target_hash: &str,
    legacy_count: usize,
    target_count: usize,
) -> bool {
    expected_hash == legacy_hash && target_hash == legacy_hash && legacy_count == target_count
}

async fn target_rows(tx: &mut sqlx::Transaction<'_, sqlx::Postgres>) -> ApiResult<Vec<LedgerRow>> {
    let rows: Vec<(String, i64, String, String, i64, i64)> = sqlx::query_as(
        "SELECT entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg FROM ledger_entries ORDER BY entry_key ASC",
    )
    .fetch_all(&mut **tx)
    .await?;
    Ok(rows
        .into_iter()
        .map(|(entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg)| LedgerRow {
            entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg,
        })
        .collect())
}

async fn replay(State(st): State<AppState>, headers: HeaderMap, Json(body): Json<Value>) -> ApiResult<Response> {
    let idem = idem_begin("POST /cutover/replay", &headers, &body)?;
    let legacy = legacy_rows()?;
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let mut conflicts: Vec<String> = Vec::new();
    for r in &legacy {
        let existing: Option<(i64, String, String, i64, i64)> = sqlx::query_as(
            "SELECT entry_version, wagon_id, track_id, amount_mm, amount_kg FROM ledger_entries WHERE entry_key = $1",
        )
        .bind(&r.entry_key)
        .fetch_optional(&mut *tx)
        .await?;
        match existing {
            None => {
                let source_hash = sha256_hex(&canonical_line(r));
                sqlx::query("INSERT INTO ledger_entries(entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg, source_hash) VALUES ($1, $2, $3, $4, $5, $6, $7)")
                    .bind(&r.entry_key)
                    .bind(r.entry_version)
                    .bind(&r.wagon_id)
                    .bind(&r.track_id)
                    .bind(r.amount_mm)
                    .bind(r.amount_kg)
                    .bind(&source_hash)
                    .execute(&mut *tx)
                    .await?;
            }
            Some((v, w, t, am, ak)) => {
                if v != r.entry_version || w != r.wagon_id || t != r.track_id || am != r.amount_mm || ak != r.amount_kg {
                    conflicts.push(r.entry_key.clone());
                }
            }
        }
    }
    let target = target_rows(&mut tx).await?;
    let legacy_hash = ledger_hash(&legacy);
    let target_hash = ledger_hash(&target);
    let state = if conflicts.is_empty() && legacy.len() == target.len() && legacy_hash == target_hash {
        "replayed"
    } else {
        "refused"
    };
    sqlx::query("UPDATE cutover_state SET state = $1, legacy_hash = $2, target_hash = $3, entry_count = $4, updated_at = now() WHERE id = 1")
        .bind(state)
        .bind(&legacy_hash)
        .bind(&target_hash)
        .bind(legacy.len() as i64)
        .execute(&mut *tx)
        .await?;
    let resp = json!({
        "state": state,
        "legacy_hash": &legacy_hash,
        "target_hash": &target_hash,
        "entry_count": legacy.len(),
        "target_count": target.len(),
        "conflicts": conflicts,
    });
    let events = vec![("cutover.replayed", "cutover", json!({ "state": state, "legacy_hash": &legacy_hash, "entry_count": legacy.len() }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn execute(State(st): State<AppState>, headers: HeaderMap, Json(body): Json<Value>) -> ApiResult<Response> {
    let idem = idem_begin("POST /cutover/execute", &headers, &body)?;
    let expected_hash = need_str(&body, "expected_hash")?;
    let legacy = legacy_rows()?;
    let legacy_hash = ledger_hash(&legacy);
    let mut tx = st.pool.begin().await?;
    if let Some((status, cached)) = idem.open(&mut tx).await? {
        tx.commit().await?;
        return Ok(ok_json(status, cached));
    }
    let current: Option<(String,)> = sqlx::query_as("SELECT state FROM cutover_state WHERE id = 1 FOR UPDATE")
        .fetch_optional(&mut *tx)
        .await?;
    let current_state = current.map(|r| r.0).unwrap_or_else(|| "not_started".to_string());
    let target = target_rows(&mut tx).await?;
    let target_hash = ledger_hash(&target);
    if !cutover_allowed(&expected_hash, &legacy_hash, &target_hash, legacy.len(), target.len()) {
        sqlx::query("UPDATE cutover_state SET state = 'refused', legacy_hash = $1, target_hash = $2, entry_count = $3, updated_at = now() WHERE id = 1")
            .bind(&legacy_hash)
            .bind(&target_hash)
            .bind(legacy.len() as i64)
            .execute(&mut *tx)
            .await?;
        tx.commit().await?;
        return Err(ApiError::conflict(
            "hash_mismatch",
            "legacy hash, target hash or expected_hash do not agree; cutover refused",
        ));
    }
    let cutover_at = Utc::now();
    sqlx::query("UPDATE cutover_state SET state = 'cutover', legacy_hash = $1, target_hash = $2, entry_count = $3, updated_at = $4 WHERE id = 1")
        .bind(&legacy_hash)
        .bind(&target_hash)
        .bind(legacy.len() as i64)
        .bind(cutover_at)
        .execute(&mut *tx)
        .await?;
    let before_state = current_state;
    let resp = json!({
        "state": "cutover",
        "legacy_hash": &legacy_hash,
        "target_hash": &target_hash,
        "entry_count": legacy.len(),
        "previous_state": before_state,
        "cutover_at": cutover_at,
    });
    let events = vec![("cutover.completed", "cutover", json!({ "legacy_hash": &legacy_hash, "entry_count": legacy.len() }))];
    finalize(tx, &st.pool, &headers, &idem, &events, 200, &resp).await?;
    Ok(ok_json(200, resp))
}

async fn status(State(st): State<AppState>) -> ApiResult<Json<Value>> {
    let row: Option<(String, Option<String>, Option<String>, Option<i64>, DateTime<Utc>)> = sqlx::query_as(
        "SELECT state, legacy_hash, target_hash, entry_count, updated_at FROM cutover_state WHERE id = 1",
    )
    .fetch_optional(&st.pool)
    .await?;
    let (state, legacy_hash, target_hash, entry_count, updated_at) =
        row.ok_or_else(|| ApiError::internal("cutover_state_missing", "cutover state row is missing"))?;
    let target_count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM ledger_entries")
        .fetch_one(&st.pool)
        .await?;
    Ok(Json(json!({
        "state": state,
        "legacy_hash": legacy_hash,
        "target_hash": target_hash,
        "entry_count": entry_count,
        "target_count": target_count,
        "updated_at": updated_at,
    })))
}
