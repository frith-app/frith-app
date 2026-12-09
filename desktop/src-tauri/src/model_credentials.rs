//! Discover the signed-in account's model API credentials without exposing them to the webview.
use crate::state::AppState;
use futures_util::StreamExt;
use serde::Deserialize;
use url::Url;

pub struct ModelCredentials {
    pub url: String,
    pub key: String,
    pub model: String,
}

#[derive(Deserialize)]
struct Response {
    url: String,
    key: String,
    model: Option<String>,
}

fn secure_url(value: &str) -> Result<Url, String> {
    let parsed = Url::parse(value).map_err(|_| "Invalid model or server URL".to_string())?;
    let loopback = match parsed.host() {
        Some(url::Host::Ipv4(ip)) => ip.is_loopback(),
        Some(url::Host::Ipv6(ip)) => ip.is_loopback(),
        Some(url::Host::Domain(name)) => name.eq_ignore_ascii_case("localhost"),
        None => false,
    };
    if !(parsed.scheme() == "https" || (parsed.scheme() == "http" && loopback))
        || parsed.host().is_none()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.query().is_some()
        || parsed.fragment().is_some()
    {
        return Err("Use HTTPS or a loopback address for the model and Shiel server".into());
    }
    Ok(parsed)
}

/// Fetch only from the configured server origin. Never forward its cookies to the model URL.
/// Redirects are disabled in AppState's HTTP client; all response sizes are capped.
pub async fn discover(state: &AppState) -> Result<ModelCredentials, String> {
    let cfg = state.current_config();
    let origin = secure_url(&cfg.server_url)?;
    if origin.path() != "/" {
        return Err("Invalid Shiel server origin".into());
    }
    let endpoint = origin
        .join("/api/api-key")
        .map_err(|_| "Invalid Shiel server origin")?;
    let mut req = state
        .http
        .get(endpoint)
        .header("Sec-Fetch-Site", "same-origin");
    if let Some(cookie) = cfg.cookie_header.as_deref().filter(|c| !c.is_empty()) {
        req = req.header("Cookie", cookie);
    }
    let response = req
        .send()
        .await
        .map_err(|_| "Could not reach Shiel for model access")?;
    if !response.status().is_success() {
        return Err("Model API access is unavailable for this account".into());
    }
    let mut stream = response.bytes_stream();
    let mut body = Vec::new();
    while let Some(chunk) = stream.next().await {
        let chunk = chunk.map_err(|_| "Could not read model access settings")?;
        if body.len().saturating_add(chunk.len()) > 65536 {
            return Err("Model access response is too large".into());
        }
        body.extend_from_slice(&chunk);
    }
    let data: Response =
        serde_json::from_slice(&body).map_err(|_| "Invalid model access response")?;
    let mut model_url = secure_url(data.url.trim())?;
    let trimmed = model_url.path().trim_end_matches('/');
    let model_path = if trimmed.ends_with("/v1") {
        trimmed.to_string()
    } else {
        format!("{trimmed}/v1")
    };
    model_url.set_path(&model_path);
    let model = data
        .model
        .filter(|m| !m.trim().is_empty() && m.len() <= 120)
        .ok_or("The Shiel server did not provide a model")?;
    if data.key.trim().is_empty() || data.key.len() > 4096 || data.key.chars().any(char::is_control)
    {
        return Err("The Shiel server did not provide a valid model key".into());
    }
    Ok(ModelCredentials {
        url: model_url.to_string().trim_end_matches('/').to_string(),
        key: data.key,
        model,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{http::HeaderMap, routing::get, Json, Router};
    use serde_json::json;
    #[test]
    fn rejects_insecure_or_ambiguous_endpoints() {
        for bad in [
            "http://example.com",
            "https://user:pass@example.com",
            "https://example.com/?x=1",
            "file:///tmp/x",
        ] {
            assert!(secure_url(bad).is_err(), "{bad}");
        }
        for good in [
            "https://example.com",
            "http://127.0.0.1:1234",
            "http://[::1]:1234",
        ] {
            assert!(secure_url(good).is_ok(), "{good}");
        }
    }

    #[tokio::test]
    async fn retrieves_account_key_from_configured_server() {
        async fn endpoint(headers: HeaderMap) -> Json<serde_json::Value> {
            assert_eq!(headers.get("cookie").unwrap(), "session=example");
            Json(json!({"url":"https://model.example", "key":"model-secret", "model":"model-a"}))
        }
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server = tokio::spawn(async move {
            axum::serve(listener, Router::new().route("/api/api-key", get(endpoint)))
                .await
                .unwrap();
        });
        let tmp = tempfile::tempdir().unwrap();
        let state = AppState::new(tmp.path().into(), tmp.path().into()).unwrap();
        state
            .update_config(|cfg| {
                cfg.server_url = format!("http://{address}");
                cfg.cookie_header = Some("session=example".into());
            })
            .unwrap();
        let creds = discover(&state).await.unwrap();
        assert_eq!(creds.url, "https://model.example/v1");
        assert_eq!(creds.key, "model-secret");
        assert_eq!(creds.model, "model-a");
        server.abort();
    }
}
