use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use chrono::{DateTime, TimeZone, Utc};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use sqlx::postgres::PgPoolOptions;
use sqlx::{PgPool, Postgres, Transaction};

pub type ApiResult<T> = Result<T, ApiError>;

#[derive(Debug)]
pub struct ApiError {
    pub status: StatusCode,
    pub code: String,
    pub message: String,
}

impl ApiError {
    pub fn new(status: StatusCode, code: &str, message: impl Into<String>) -> Self {
        Self { status, code: code.to_string(), message: message.into() }
    }
    pub fn bad_request(code: &str, message: impl Into<String>) -> Self {
        Self::new(StatusCode::BAD_REQUEST, code, message)
    }
    pub fn conflict(code: &str, message: impl Into<String>) -> Self {
        Self::new(StatusCode::CONFLICT, code, message)
    }
    pub fn unprocessable(code: &str, message: impl Into<String>) -> Self {
        Self::new(StatusCode::UNPROCESSABLE_ENTITY, code, message)
    }
    pub fn not_found(code: &str, message: impl Into<String>) -> Self {
        Self::new(StatusCode::NOT_FOUND, code, message)
    }
    pub fn internal(code: &str, message: impl Into<String>) -> Self {
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, code, message)
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.status, Json(json!({ "error": self.code, "message": self.message }))).into_response()
    }
}

impl From<sqlx::Error> for ApiError {
    fn from(e: sqlx::Error) -> Self {
        if let Some(db) = e.as_database_error() {
            if let Some(c) = db.constraint() {
                let mapped = match c {
                    "hump_run_unique" => Some((StatusCode::CONFLICT, "hump_slot_conflict")),
                    "arrival_seq_unique" => Some((StatusCode::CONFLICT, "arrival_seq_conflict")),
                    "plan_version_unique" => Some((StatusCode::CONFLICT, "plan_version_conflict")),
                    "wagon_seq_unique" => Some((StatusCode::CONFLICT, "wagon_seq_conflict")),
                    "shifts_no_overlap" => Some((StatusCode::CONFLICT, "shift_overlap")),
                    "tasks_no_overlap" => Some((StatusCode::CONFLICT, "task_overlap")),
                    "track_occupancy_pkey" => Some((StatusCode::CONFLICT, "wagon_already_placed")),
                    "idempotency_pkey" => Some((StatusCode::CONFLICT, "idempotency_conflict")),
                    _ => None,
                };
                if let Some((status, code)) = mapped {
                    return ApiError::new(status, code, format!("constraint violated: {}", c));
                }
            }
        }
        ApiError::internal("db_error", e.to_string())
    }
}

pub fn canonical_json(v: &Value) -> String {
    match v {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            let parts: Vec<String> = keys
                .iter()
                .map(|k| format!("{}:{}", serde_json::to_string(k).unwrap_or_default(), canonical_json(&map[*k])))
                .collect();
            format!("{{{}}}", parts.join(","))
        }
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(canonical_json).collect();
            format!("[{}]", parts.join(","))
        }
        _ => v.to_string(),
    }
}

pub fn sha256_hex(s: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(s.as_bytes());
    hex::encode(hasher.finalize())
}

pub fn parse_ts(s: &str) -> ApiResult<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(s)
        .map(|d| d.with_timezone(&Utc))
        .map_err(|_| ApiError::bad_request("invalid_timestamp", format!("invalid RFC3339 timestamp: {}", s)))
}

pub fn truncate_second(t: DateTime<Utc>) -> DateTime<Utc> {
    match Utc.timestamp_opt(t.timestamp(), 0) {
        chrono::LocalResult::Single(v) => v,
        _ => t,
    }
}

pub fn need_str(v: &Value, key: &str) -> ApiResult<String> {
    v.get(key)
        .and_then(|x| x.as_str())
        .map(|s| s.to_string())
        .ok_or_else(|| ApiError::bad_request("invalid_request", format!("missing string field: {}", key)))
}

pub fn need_i64(v: &Value, key: &str) -> ApiResult<i64> {
    v.get(key)
        .and_then(|x| x.as_i64())
        .ok_or_else(|| ApiError::bad_request("invalid_request", format!("missing integer field: {}", key)))
}

pub fn require_key(headers: &HeaderMap) -> ApiResult<String> {
    headers
        .get("idempotency-key")
        .and_then(|v| v.to_str().ok())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .ok_or_else(|| ApiError::bad_request("idempotency_key_required", "Idempotency-Key header is required for write requests"))
}

pub fn injected_failure(headers: &HeaderMap) -> bool {
    headers
        .get("x-inject-failure")
        .and_then(|v| v.to_str().ok())
        .map(|v| v == "pre_outbox")
        .unwrap_or(false)
}

#[derive(Clone)]
pub struct Idem {
    pub scope: String,
    pub key: String,
    pub req_hash: String,
}

pub fn idem_begin(scope: &str, headers: &HeaderMap, body: &Value) -> ApiResult<Idem> {
    let key = require_key(headers)?;
    Ok(Idem { scope: scope.to_string(), key, req_hash: sha256_hex(&canonical_json(body)) })
}

impl Idem {
    pub async fn open(&self, _tx: &mut Transaction<'_, Postgres>) -> ApiResult<Option<(u16, Value)>> {
        // Legacy behaviour: no idempotency record is kept.
        Ok(None)
    }

    pub async fn store(&self, _tx: &mut Transaction<'_, Postgres>, _status: u16, _body: &Value) -> ApiResult<()> {
        Ok(())
    }
}

pub async fn outbox_push(tx: &mut Transaction<'_, Postgres>, topic: &str, aggregate_id: &str, payload: &Value) -> ApiResult<()> {
    sqlx::query("INSERT INTO outbox(topic, aggregate_id, payload) VALUES ($1, $2, $3)")
        .bind(topic)
        .bind(aggregate_id)
        .bind(payload.clone())
        .execute(&mut **tx)
        .await?;
    Ok(())
}

pub async fn finalize(
    tx: Transaction<'_, Postgres>,
    pool: &PgPool,
    headers: &HeaderMap,
    _idem: &Idem,
    events: &[(&str, &str, Value)],
    status: u16,
    resp: &Value,
) -> ApiResult<()> {
    tx.commit().await?;
    for (topic, aggregate_id, payload) in events {
        sqlx::query("INSERT INTO outbox(topic, aggregate_id, payload) VALUES ($1, $2, $3)")
            .bind(*topic)
            .bind(*aggregate_id)
            .bind(payload.clone())
            .execute(pool)
            .await?;
    }
    if injected_failure(headers) {
        return Err(ApiError::internal("injected_failure", "injected failure before commit"));
    }
    let _ = (status, resp);
    Ok(())
}

pub fn ok_json(status: u16, body: Value) -> Response {
    let code = StatusCode::from_u16(status).unwrap_or(StatusCode::OK);
    (code, Json(body)).into_response()
}

pub async fn open_pool(max_conns: u32) -> PgPool {
    let url = std::env::var("RAKELOOM_PG_DSN").expect("RAKELOOM_PG_DSN is required");
    PgPoolOptions::new()
        .max_connections(max_conns)
        .acquire_timeout(std::time::Duration::from_secs(15))
        .connect(&url)
        .await
        .expect("connect postgres")
}