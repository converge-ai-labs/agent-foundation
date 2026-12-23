mod generated {
    #![allow(clippy::all, unused_variables)]

    include!(concat!(env!("OUT_DIR"), "/eip_wire.rs"));
}

pub use generated::*;

#[cfg(test)]
mod tests {
    use serde::{Serialize, de::DeserializeOwned};

    use super::{
        CpuTimeSeconds, DataFrame, DataFrameKind, DataResetStatus, DeviceMetricsParams,
        DeviceMetricsResult, EIP_PROTO_PACKAGE, EIP_PROTOCOL_MAJOR, EIP_PROTOCOL_MINOR,
        EIP_PROTOCOL_VERSION, EIPCallContext, EIPError, EIPLimits, EIPServerInfo, EipValidate,
        EncodedBytes, EnvironmentReadinessParams, EnvironmentReadinessResult, ErrorType,
        FileFindParams, FileSearchMatch, FileSearchParams, FileSearchResult, FileStatParams,
        FileStatResult, InitializeParams, JsonRpcErrorResponse, JsonRpcRequest,
        JsonRpcSuccessResponse, METHODS, OutputInfo, OutputReadParams, OutputReference,
        ProcessWriteStdinParams, ReceiptGetParams, ShellExecParams, SystemInfo, SystemMetrics,
        decode, decode_data_frame, encode, encode_data_frame,
    };

    #[test]
    fn browser_tunnel_token_is_redacted_in_request_debug_but_preserved_on_the_wire() {
        let token = "synthetic-test-token";
        let payload = serde_json::json!({
            "jsonrpc": "2.0", "id": 1, "method": "browser.open_cdp",
            "params": {
                "expected_device_id": "device", "expected_generation": 1,
                "expected_slot": "bs-id", "tunnel_token": token,
            },
        });
        let request: JsonRpcRequest = decode(&payload.to_string()).unwrap();
        let params: super::BrowserOpenCdpParams =
            serde_json::from_value(payload["params"].clone()).unwrap();
        assert!(!format!("{request:?}").contains(token));
        assert!(!format!("{params:?}").contains(token));
        assert_eq!(serde_json::to_value(request).unwrap(), payload);
    }

    fn assert_golden<T>(value: serde_json::Value)
    where
        T: DeserializeOwned + Serialize + EipValidate,
    {
        let payload = serde_json::to_string(&value).expect("fixture is JSON");
        let decoded: T = decode(&payload).expect("fixture follows EIP profile");
        let encoded = encode(&decoded).expect("model encodes canonically");
        assert_eq!(
            encoded,
            serde_json::to_vec(&value).expect("fixture encodes")
        );
        assert_eq!(
            serde_json::to_value(decoded).expect("model serializes"),
            value
        );
    }

    #[test]
    fn empty_allowlist_keeps_its_discriminator_when_default_fields_are_omitted() {
        let decoded: super::EgressDestinations = decode(r#"{"mode":"allowlist"}"#).unwrap();
        assert!(
            matches!(&decoded, super::EgressDestinations::Allowlist(policy) if policy.hosts.is_empty())
        );
        assert_eq!(encode(&decoded).unwrap(), br#"{"mode":"allowlist"}"#);
        let public: super::EgressDestinations = decode(r#"{"mode":"public"}"#).unwrap();
        assert!(matches!(public, super::EgressDestinations::Public(_)));
        assert!(decode::<super::EgressDestinations>(r#"{"mode":"unknown"}"#).is_err());
    }

    #[test]
    fn accessibility_helper_json_preserves_discriminators_and_defaults() {
        use super::EipExpandedJson;
        let read: super::AccessibilityRead = decode(r#"{"kind":"text"}"#).unwrap();
        assert!(matches!(
            read,
            super::AccessibilityRead::AccessibilityTextRead(_)
        ));
        assert_eq!(
            read.expanded_json().unwrap(),
            serde_json::json!({"kind":"text", "span":null})
        );
        let encoded = String::from_utf8(encode(&read).unwrap()).unwrap();
        let round_trip: super::AccessibilityRead = decode(&encoded).unwrap();
        assert_eq!(round_trip, read);
        for kind in ["document", "numeric_value", "scroll", "selection"] {
            let value: super::AccessibilityRead =
                decode(&format!(r#"{{"kind":"{kind}"}}"#)).unwrap();
            assert_eq!(value.expanded_json().unwrap()["kind"], kind);
        }
        let table: super::AccessibilityRead = decode(r#"{"kind":"table"}"#).unwrap();
        let full = table.expanded_json().unwrap();
        assert_eq!(full["row"], 0);
        assert_eq!(full["rows"], 1);
        assert_eq!(full["include_headers"], true);
        let scope: super::AccessibilityRootScope = decode("{}").unwrap();
        assert_eq!(scope.expanded_json().unwrap()["kind"], "windows");
        let span: super::AccessibilityRangeQuery =
            decode(r#"{"kind":"span","span":{"unit":"atspi_character","start":0,"end":2}}"#)
                .unwrap();
        assert_eq!(span.expanded_json().unwrap()["kind"], "span");
        let wrong = decode::<super::AccessibilityRead>(r#"{"kind":"invented"}"#);
        assert!(wrong.is_err());
    }

    #[test]
    fn discriminated_union_rejects_shared_invalid_queries() {
        let fixture: serde_json::Value =
            serde_json::from_str(include_str!("../../protocol/eip/v1/testdata/golden.json"))
                .unwrap();
        for query in fixture["invalid_accessibility_range_queries"]
            .as_array()
            .unwrap()
        {
            assert!(
                decode::<super::AccessibilityRangeQuery>(&query.to_string()).is_err(),
                "{query}"
            );
        }
        let shorthand: super::AccessibilityRangeAcquireActiveComposition = decode("{}").unwrap();
        assert_eq!(shorthand.kind, "active_composition");
    }

    #[test]
    fn accessibility_nested_message_defaults_match_explicit_empty_objects() {
        let defaults = super::AccessibilityLimits::default();
        let explicit: super::AccessibilityLimits = decode("{}").unwrap();
        assert_eq!(defaults, explicit);
        defaults.validate().unwrap();
        assert_eq!(defaults.max_nodes, 256);
        let omitted: super::ComputerA11yInspectParams = decode(
            r#"{"context":{"operation_id":"foreign-node"},"node":{"backend":"atspi","backend_epoch":"aep_test","node_handle":"an_test"}}"#,
        ).unwrap();
        assert_eq!(omitted.limits, explicit);
    }

    #[test]
    fn accessibility_operand_presence_preserves_explicit_clear() {
        assert!(decode::<super::AXChildrenSelectedChildrenSet>(r#"{}"#).is_err());
        assert!(decode::<super::AXRanges>(r#"{}"#).is_err());
        assert!(decode::<super::AtspiDocumentSelections>(r#"{}"#).is_err());
        let value: super::AXChildrenSelectedChildrenSet = decode(r#"{"children":[]}"#).unwrap();
        let encoded: serde_json::Value = serde_json::from_slice(&encode(&value).unwrap()).unwrap();
        assert_eq!(encoded["children"], serde_json::json!([]));
        assert_eq!(encoded["op"], "selected_children_set");
        let value: super::AXRanges = decode(r#"{"ranges":[]}"#).unwrap();
        assert_eq!(
            encode(&value).unwrap(),
            br#"{"op":"text_ranges_select","ranges":[]}"#
        );
    }

    #[test]
    fn accessibility_numeric_domains_preserve_native_units() {
        for count in [-10001, -10000, -1, 0, 10000, 10001] {
            let payload = serde_json::json!({"unit": "character", "count": count}).to_string();
            assert_eq!(
                decode::<super::AccessibilityRangeMoveMove>(&payload).is_ok(),
                (-10000..=10000).contains(&count)
            );
        }
        for size in [-1.0, 0.0, 0.5, 1.0] {
            let payload = serde_json::json!({"width": size, "height": size}).to_string();
            assert_eq!(decode::<super::UIAResize>(&payload).is_ok(), size > 0.0);
        }
        for percent in [-1.0, 0.0, 0.5, 100.0, 101.0] {
            let payload = serde_json::json!({"horizontal": percent}).to_string();
            assert_eq!(
                decode::<super::UIAScrollPercent>(&payload).is_ok(),
                (0.0..=100.0).contains(&percent)
            );
        }
    }

    #[test]
    fn accessibility_text_and_json_primitives_match_python_profile() {
        for text in [
            String::new(),
            "😀".repeat(16384),
            "😀".repeat(16385),
            "a\0b".to_owned(),
        ] {
            let payload = serde_json::json!({"value": text}).to_string();
            assert_eq!(
                decode::<super::AXStringValue>(&payload).is_ok(),
                text.len() <= 65536 && !text.contains('\0')
            );
        }
        for value in [
            serde_json::json!(null),
            serde_json::json!({}),
            serde_json::json!([]),
        ] {
            let payload = serde_json::json!({"value": value}).to_string();
            assert!(decode::<super::AccessibilityScalar>(&payload).is_err());
        }
        for value in [
            serde_json::json!(false),
            serde_json::json!(-42),
            serde_json::json!(0.5),
            serde_json::json!(""),
        ] {
            let payload = serde_json::json!({"value": value}).to_string();
            assert!(decode::<super::AccessibilityScalar>(&payload).is_ok());
        }
        for value in [
            serde_json::json!(null),
            serde_json::json!(42),
            serde_json::json!({}),
        ] {
            let payload = serde_json::json!({"states": {"enabled": value}}).to_string();
            assert!(decode::<super::AccessibilityFind>(&payload).is_err());
        }
    }

    #[test]
    fn generated_registry_has_complete_v1_surface() {
        assert_eq!(EIP_PROTOCOL_VERSION, "1.0");
        assert_eq!((EIP_PROTOCOL_MAJOR, EIP_PROTOCOL_MINOR), (1, 0));
        assert_eq!(EIP_PROTO_PACKAGE, "a13n.agent_envd.eip.v1");
        assert_eq!(METHODS.len(), 153);
        assert!(
            METHODS
                .iter()
                .all(|method| method.kind == "request_response")
        );
        assert_eq!(ErrorType::IntegrityMismatch.code(), -32061);
        assert_eq!(
            METHODS
                .iter()
                .filter(|method| method.replay_class == "active_only")
                .count(),
            35
        );
        assert_eq!(
            METHODS
                .iter()
                .filter(|method| method.replay_class == "terminal_evidence")
                .count(),
            103
        );
        assert_eq!(
            METHODS
                .iter()
                .filter(|method| method.replay_class == "ledger_external")
                .map(|method| method.name)
                .collect::<Vec<_>>(),
            vec![
                "browser.describe",
                "browser.open_cdp",
                "browser.open_resumable_cdp",
                "browser.prepare",
                "browser.stop",
                "device.describe",
                "device.metrics",
                "directory.list",
                "egress.update",
                "initialize",
                "session.attach",
                "session.close",
                "session.detach",
                "session.keepalive",
                "session.open"
            ]
        );
        let transfer_methods = METHODS
            .iter()
            .filter(|method| method.transfer_action.is_some())
            .collect::<Vec<_>>();
        assert_eq!(transfer_methods.len(), 10);
        for (name, action) in [
            ("computer.zoom", "open"),
            ("computer.open_screen_stream", "open"),
            ("computer.close_screen_stream", "close"),
        ] {
            let method = METHODS
                .iter()
                .find(|method| method.name == name)
                .unwrap_or_else(|| panic!("{name} is registered"));
            assert_eq!(method.replay_class, "active_only");
            assert_eq!(method.transfer_action, Some(action));
            assert_eq!(method.transfer_direction, Some("server_to_client"));
        }
        assert!(
            transfer_methods
                .iter()
                .all(|method| method.transfer_direction.is_some())
        );
    }

    #[test]
    fn rust_models_match_shared_golden_values() {
        let fixture: serde_json::Value =
            serde_json::from_str(include_str!("../../protocol/eip/v1/testdata/golden.json"))
                .expect("golden fixture is valid JSON");
        for case in fixture["cases"].as_array().expect("cases is an array") {
            let value = case["value"].clone();
            match case["type"].as_str().expect("case type is a string") {
                "SystemInfo" => assert_golden::<SystemInfo>(value),
                "DeviceMetricsParams" => assert_golden::<DeviceMetricsParams>(value),
                "DeviceMetricsResult" => assert_golden::<DeviceMetricsResult>(value),
                "InitializeParams" => assert_golden::<InitializeParams>(value),
                "EnvironmentReadinessParams" => assert_golden::<EnvironmentReadinessParams>(value),
                "EnvironmentReadinessResult" => assert_golden::<EnvironmentReadinessResult>(value),
                "FileFindParams" => assert_golden::<FileFindParams>(value),
                "FileSearchParams" => assert_golden::<FileSearchParams>(value),
                "FileSearchMatch" => assert_golden::<FileSearchMatch>(value),
                "FileSearchResult" => assert_golden::<FileSearchResult>(value),
                "FileStatParams" => assert_golden::<FileStatParams>(value),
                "FileStatResult" => assert_golden::<FileStatResult>(value),
                "ShellExecParams" => assert_golden::<ShellExecParams>(value),
                "OutputReadParams" => assert_golden::<OutputReadParams>(value),
                "ProcessWriteStdinParams" => assert_golden::<ProcessWriteStdinParams>(value),
                "ReceiptGetParams" => assert_golden::<ReceiptGetParams>(value),
                "EIPError" => assert_golden::<EIPError>(value),
                other => panic!("unhandled golden fixture type: {other}"),
            }
        }
    }

    #[test]
    fn rust_models_apply_and_canonically_omit_explicit_defaults() {
        let value = serde_json::json!({
            "context": {"operation_id": "op-defaults"},
            "request": {
                "command": {
                    "kind": "argv",
                    "executable_spec": {"kind": "name", "name": "true"},
                    "arguments": []
                },
                "cwd": {"path": "/repo"},
                "environment": {"set": {}, "unset": []},
                "limits": {},
                "keep_stdin_open": false
            }
        });
        let payload = serde_json::to_string(&value).expect("fixture is JSON");

        let decoded: ShellExecParams = decode(&payload).expect("fixture follows EIP profile");

        assert!(decoded.request.environment.set.is_empty());
        assert!(decoded.request.environment.unset.is_empty());
        assert!(decoded.request.limits.wall_time_ms.is_none());
        assert_eq!(
            serde_json::to_value(decoded).expect("model serializes"),
            serde_json::json!({
                "context": {"operation_id": "op-defaults"},
                "request": {
                    "command": {
                        "kind": "argv",
                        "executable_spec": {"kind": "name", "name": "true"}
                    },
                    "cwd": {"path": "/repo"}
                }
            })
        );
    }

    #[test]
    fn monitoring_floats_enforce_finite_fractional_bounds() {
        for value in [0.0, 0.25, 99.99, 100.0] {
            assert!(decode::<SystemMetrics>(&format!(r#"{{"cpu_busy_percent":{value}}}"#)).is_ok());
        }
        for value in [-0.01, 100.01, f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
            let mut metrics: SystemMetrics = decode("{}").unwrap();
            metrics.cpu_busy_percent = Some(value);
            assert!(encode(&metrics).is_err(), "accepted {value}");
        }
        for value in [-0.01, f64::NAN, f64::INFINITY] {
            let mut seconds: CpuTimeSeconds = decode("{}").unwrap();
            seconds.user = Some(value);
            assert!(encode(&seconds).is_err());
        }
        assert!(decode::<SystemMetrics>(r#"{"cpu_busy_percent":100.01}"#).is_err());
        let absent = decode::<SystemMetrics>(r#"{"cpu_busy_percent":null}"#).unwrap();
        assert_eq!(encode(&absent).unwrap(), b"{}");
    }

    fn valid_eip_limits() -> serde_json::Value {
        serde_json::json!({
            "max_request_bytes": 1,
            "max_response_bytes": 1,
            "max_concurrent_operations": 1,
            "max_processes": 1,
            "max_operation_duration_ms": 1,
            "max_output_preview_bytes": 1,
            "max_output_bytes_per_stream": 1,
            "max_transfer_frame_bytes": 26,
            "max_concurrent_file_transfers": 1,
            "max_file_transfer_bytes": 1,
            "max_file_bytes": 1
        })
    }

    #[test]
    fn rust_eip_limits_define_valid_output_bounds() {
        let limits = valid_eip_limits();
        assert!(decode::<EIPLimits>(&limits.to_string()).is_ok());

        for (field, value) in [
            ("max_request_bytes", 0),
            ("max_output_preview_bytes", 2),
            ("max_transfer_frame_bytes", 25),
            ("max_file_transfer_bytes", 0),
        ] {
            let mut invalid = limits.clone();
            invalid[field] = value.into();
            assert!(decode::<EIPLimits>(&invalid.to_string()).is_err());
        }
    }

    #[test]
    fn rust_jsonrpc_integer_ids_use_signed_64_bit_range() {
        let request_max = r#"{"jsonrpc":"2.0","id":9223372036854775807,"method":"environment.describe","params":{}}"#;
        let request_over = r#"{"jsonrpc":"2.0","id":9223372036854775808,"method":"environment.describe","params":{}}"#;
        assert!(decode::<JsonRpcRequest>(request_max).is_ok());
        assert!(decode::<JsonRpcRequest>(request_over).is_err());

        let success_min = r#"{"jsonrpc":"2.0","id":-9223372036854775808,"result":{}}"#;
        let success_under = r#"{"jsonrpc":"2.0","id":-9223372036854775809,"result":{}}"#;
        assert!(decode::<JsonRpcSuccessResponse>(success_min).is_ok());
        assert!(decode::<JsonRpcSuccessResponse>(success_under).is_err());

        let error_max = r#"{"jsonrpc":"2.0","id":9223372036854775807,"error":{"code":-32603,"message":"internal error","data":{"error_type":"internal_error","retry_hint":"never","dispatch_stage":"unknown"}}}"#;
        let error_over = r#"{"jsonrpc":"2.0","id":9223372036854775808,"error":{"code":-32603,"message":"internal error","data":{"error_type":"internal_error","retry_hint":"never","dispatch_stage":"unknown"}}}"#;
        let error_missing_id = r#"{"jsonrpc":"2.0","error":{"code":-32603,"message":"internal error","data":{"error_type":"internal_error","retry_hint":"never","dispatch_stage":"unknown"}}}"#;
        assert!(decode::<JsonRpcErrorResponse>(error_max).is_ok());
        assert!(decode::<JsonRpcErrorResponse>(error_over).is_err());
        assert!(decode::<JsonRpcErrorResponse>(error_missing_id).is_err());
    }

    #[test]
    fn rust_jsonrpc_string_ids_use_utf8_bytes() {
        let payload = |id: &str| {
            serde_json::json!({
                "jsonrpc":"2.0", "id":id, "method":"environment.describe", "params":{}
            })
            .to_string()
        };
        let maximum = "🧪".repeat(32);
        assert!(decode::<JsonRpcRequest>(&payload(&maximum)).is_ok());
        for id in [String::new(), maximum + "a"] {
            assert!(decode::<JsonRpcRequest>(&payload(&id)).is_err());
        }
    }

    #[test]
    fn rust_jsonrpc_response_payloads_are_exclusive_by_presence() {
        let error = serde_json::json!({
            "code": -32603, "message": "internal error",
            "data": {"error_type":"internal_error","retry_hint":"never","dispatch_stage":"unknown"}
        });
        for value in [
            serde_json::json!({"jsonrpc":"2.0", "id":1, "result":{}, "error":null}),
            serde_json::json!({"jsonrpc":"2.0", "id":1, "result":{}, "error":error}),
            serde_json::json!({"jsonrpc":"2.0", "id":1, "result":null, "error":error}),
            serde_json::json!({"jsonrpc":"2.0", "id":1}),
        ] {
            assert!(
                decode::<JsonRpcSuccessResponse>(&value.to_string()).is_err(),
                "{value}"
            );
            assert!(
                decode::<JsonRpcErrorResponse>(&value.to_string()).is_err(),
                "{value}"
            );
        }
    }

    #[test]
    fn rust_generated_jsonrpc_envelope_rejects_reserved_extensions() {
        let valid = r#"{"jsonrpc":"2.0","id":"request-1","method":"environment.describe","params":{},"trace_context":"value"}"#;
        let decoded = decode::<JsonRpcRequest>(valid).expect("ordinary extensions are accepted");
        let reencoded = encode(&decoded).expect("envelope encodes");
        assert!(
            !String::from_utf8(reencoded)
                .expect("JSON is UTF-8")
                .contains("trace_context")
        );

        let reserved = r#"{"jsonrpc":"2.0","id":"request-1","method":"environment.describe","params":{},"eip_authority":"unexpected"}"#;
        assert!(decode::<JsonRpcRequest>(reserved).is_err());
    }

    #[test]
    fn rust_error_ignores_additive_fields_but_rejects_removed_discriminator() {
        let removed_identity = r#"{"code":-32022,"message":"gap","data":{"error_type":"retention_gap","retry_hint":"never","dispatch_stage":"completed"}}"#;
        assert!(decode::<EIPError>(removed_identity).is_err());

        let removed_bounds = r#"{"code":-32603,"message":"wrong","data":{"error_type":"internal_error","retry_hint":"never","dispatch_stage":"completed","available_start":0,"available_end":1}}"#;
        assert!(decode::<EIPError>(removed_bounds).is_ok());
    }

    #[test]
    fn rust_encoder_rejects_structurally_invalid_models() {
        assert!(
            encode(&EIPServerInfo {
                name: "not-a13n-envd".to_owned(),
                version: "1.0.0".to_owned(),
            })
            .is_err()
        );
        assert!(
            encode(&OutputInfo {
                reference: OutputReference("output-1".to_owned()),
                producer_complete: true,
                content_complete: true,
                produced_bytes: 2,
                retained_bytes: 1,
                preview: Some(EncodedBytes {
                    encoding: "base64".to_owned(),
                    data: "YQ".to_owned(),
                }),
            })
            .is_err()
        );
    }

    #[test]
    fn rust_operation_ids_use_the_canonical_character_bound() {
        let maximum = "🧪".repeat(128);
        let valid = serde_json::json!({"operation_id": maximum});
        assert!(decode::<EIPCallContext>(&valid.to_string()).is_ok());

        let too_long = serde_json::json!({"operation_id": "🧪".repeat(129)});
        assert!(decode::<EIPCallContext>(&too_long.to_string()).is_err());
    }

    #[test]
    fn rust_decoder_rejects_profile_violations() {
        let zero_generation = r#"{"code":-32603,"message":"invalid generation","data":{"error_type":"internal_error","retry_hint":"never","dispatch_stage":"pre_dispatch","generation":0}}"#;
        assert!(decode::<EIPError>(zero_generation).is_err());

        let unknown =
            r#"{"context":{"operation_id":"op","principal":"caller"},"path":{"path":"/repo"}}"#;
        assert!(decode::<FileStatParams>(unknown).is_err());

        let invalid_path = r#"{"context":{"operation_id":"op"},"path":{"path":"/repo/../secret"}}"#;
        assert!(decode::<FileStatParams>(invalid_path).is_err());

        let missing_reference = r#"{"producer_complete":true,"content_complete":true,"produced_bytes":1,"retained_bytes":1,"preview":{"encoding":"base64","data":"YQ"}}"#;
        assert!(decode::<OutputInfo>(missing_reference).is_err());
        let valid_output = r#"{"reference":"output-1","producer_complete":true,"content_complete":true,"produced_bytes":1,"retained_bytes":1,"preview":{"encoding":"base64","data":"YQ"}}"#;
        assert!(decode::<OutputInfo>(valid_output).is_ok());
        let incomplete_claim = r#"{"reference":"output-1","producer_complete":true,"content_complete":true,"produced_bytes":2,"retained_bytes":1,"preview":{"encoding":"base64","data":"YQ"}}"#;
        assert!(decode::<OutputInfo>(incomplete_claim).is_err());
        let removed_capture_field = r#"{"reference":"output-1","producer_complete":true,"content_complete":true,"produced_bytes":1,"retained_bytes":1,"captured_bytes":1,"preview":{"encoding":"base64","data":"YQ"}}"#;
        assert!(decode::<OutputInfo>(removed_capture_field).is_ok());

        let missing_position = r#"{"context":{"operation_id":"op"},"reference":"output-1"}"#;
        assert!(decode::<OutputReadParams>(missing_position).is_err());

        let missing_receipt_selector = r#"{"context":{"operation_id":"op-query"}}"#;
        assert!(decode::<ReceiptGetParams>(missing_receipt_selector).is_err());
        let duplicate_receipt_selector = r#"{"context":{"operation_id":"op-query"},"receipt_ref":"receipt-1","operation_id":"op-target"}"#;
        assert!(decode::<ReceiptGetParams>(duplicate_receipt_selector).is_err());

        let duplicate_map_key = r#"{"context":{"operation_id":"op"},"request":{"command":{"kind":"argv","executable_spec":{"kind":"name","name":"true"}},"cwd":{"path":"/repo"},"environment":{"set":{"PATH":"one","PATH":"two"}}}}"#;
        assert!(decode::<ShellExecParams>(duplicate_map_key).is_err());
    }

    fn decode_hex(value: &str) -> Vec<u8> {
        assert_eq!(value.len() % 2, 0);
        value
            .as_bytes()
            .as_chunks::<2>()
            .0
            .iter()
            .map(|pair| {
                let high = char::from(pair[0]).to_digit(16).expect("hex digit");
                let low = char::from(pair[1]).to_digit(16).expect("hex digit");
                ((high << 4) | low) as u8
            })
            .collect()
    }

    #[test]
    fn rust_data_frame_codec_matches_shared_golden_frames() {
        let fixture: serde_json::Value = serde_json::from_str(include_str!(
            "../../protocol/eip/v1/testdata/data-frame-golden.json"
        ))
        .expect("data-frame fixture is valid JSON");
        for case in fixture["cases"].as_array().expect("cases is an array") {
            let kind = match case["kind"].as_str().expect("kind is a string") {
                "attach" => DataFrameKind::Attach,
                "attached" => DataFrameKind::Attached,
                "chunk" => DataFrameKind::Chunk,
                "end" => DataFrameKind::End,
                "end_ack" => DataFrameKind::EndAck,
                "reset" => DataFrameKind::Reset,
                "credit" => DataFrameKind::Credit,
                other => panic!("unknown fixture kind: {other}"),
            };
            let reset_status = case["reset_status"].as_str().map(|value| match value {
                "source" => DataResetStatus::Source,
                other => panic!("unknown fixture reset status: {other}"),
            });
            let frame = DataFrame {
                session_id: case["session_id"].as_str().unwrap().to_owned(),
                kind,
                handle: case["handle"]
                    .as_str()
                    .expect("handle is a string")
                    .to_owned(),
                offset: case["offset"].as_u64().expect("offset is uint64"),
                payload: decode_hex(case["payload_hex"].as_str().expect("payload is hex")),
                reset_status,
            };
            let expected = decode_hex(case["frame_hex"].as_str().expect("frame is hex"));
            assert_eq!(
                encode_data_frame(&frame, 1024).expect("fixture frame encodes"),
                expected
            );
            assert_eq!(
                decode_data_frame(&expected, 1024).expect("fixture frame decodes"),
                frame
            );
        }
    }

    #[test]
    fn rust_data_frame_codec_rejects_structural_violations() {
        let valid = encode_data_frame(
            &DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: "reader-1".to_owned(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            },
            1024,
        )
        .expect("valid frame encodes");

        for (index, value) in [(0, b'X'), (4, 2), (5, 99), (10, 1), (7, 1)] {
            let mut invalid = valid.clone();
            invalid[index] = value;
            assert!(decode_data_frame(&invalid, 1024).is_err());
        }
        assert!(decode_data_frame(&valid[..valid.len() - 1], 1024).is_err());
        let mut trailing = valid.clone();
        trailing.push(0);
        assert!(decode_data_frame(&trailing, 1024).is_err());
        assert!(decode_data_frame(&valid, valid.len() - 1).is_err());

        for frame in [
            DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::End,
                handle: "reader-1".to_owned(),
                offset: 1,
                payload: vec![1],
                reset_status: None,
            },
            DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Reset,
                handle: "reader-1".to_owned(),
                offset: 1,
                payload: Vec::new(),
                reset_status: None,
            },
            DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: String::new(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            },
            DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Chunk,
                handle: "reader-1".to_owned(),
                offset: u64::MAX,
                payload: vec![1],
                reset_status: None,
            },
        ] {
            assert!(encode_data_frame(&frame, 1024).is_err());
        }
    }
}
