# Architecture Record · Day 24 · Track 3

## 1. System overview

CLI đọc 100 input theo bộ case L3A, gọi tuần tự solve_case(case, gateway, trace), kiểm schema rồi ghi output. Lớp L3B vẫn dùng contract day24-l3a-output-v2 của starter.

```text
Input → Coordinator → Order/item → Payment → Shipment → Refund → Policy
                         │            │          │         │        │
                         └────────────┴──────────┴─────────┴────────┘
                                      ResilientGateway → MCP server
                  Coordinator tổng hợp → Verifier → Output + Trace
```

Các agent là vai trò logic trong một hàm async, dùng helper và biến cục bộ, chưa phải tiến trình độc lập hoặc hội thoại LLM. Coordinator chọn nhánh theo evidence và cờ từ khóa từ lời khách. Tiền tính bằng Decimal và ROUND_HALF_UP đến hai chữ số. Workflow không đọc file dữ liệu server.

## 2. Agent ownership

| Actor | Input | Quyền tool và trách nhiệm | Output/handoff |
|---|---|---|---|
| Coordinator | case, referenced_order_ids, kết quả agent | Không gọi tool trực tiếp; chọn order đầu tiên được tham chiếu, phân công, ghép output | task_assigned, output dự thảo |
| Order/item | case_id, order_id | get_order, get_order_items: trạng thái, item, seller, giá, freight | ORDER_LOOKUP_COMPLETE hoặc ORDER_SOURCE_UNAVAILABLE; data hoặc None |
| Payment | case_id, order_id | get_payments: captured total, nhóm authorization_id và amount, đối chiếu tiền hàng + freight | PAYMENTS_CHECKED hoặc PAYMENT_SOURCE_UNAVAILABLE |
| Shipment | case_id, order_id | get_shipment: ngày giao, ngày hẹn và thời điểm bàn giao | SHIPMENT_CHECKED hoặc SHIPMENT_SOURCE_UNAVAILABLE |
| Refund | case_id, order_id | get_refunds: status, amount, requested_at, expected_by | REFUNDS_CHECKED hoặc REFUND_SOURCE_UNAVAILABLE |
| Policy | case_id và topics theo lời khách/evidence | get_policy: refund, payments, late_delivery, refund_sla, data_sources khi cần | POLICIES_CHECKED / POLICY_SOURCE_UNAVAILABLE / NO_POLICY_REQUIRED; policy_decided cho policy đã nhận |
| Verifier | Output, observed_refs, entity và party IDs hợp lệ | Không gọi tool; _verified kiểm invariant | verification_completed: PASS hoặc DOWNGRADED_TO_INSUFFICIENT_EVIDENCE |

Không gọi get_product, get_seller, get_customer trong workflow này. Phân quyền thể hiện qua call site trong code; chưa có ACL độc lập theo actor.

## 3. Giao tiếp giữa các agent

Coordinator ghi task_assigned với target và decision_code. Helper fetch nhận actor, tool, case_id, arguments, trả dict data hoặc None. Dữ liệu truyền qua biến cục bộ của case, chưa có message bus hay message envelope riêng. Handoff ghi actor, target=coordinator và mã hoàn tất hoặc nguồn lỗi. Tất cả event được liên kết bằng case_id.

Các bước chạy tuần tự; không có vòng tự gọi lại giữa agent, mỗi topic policy chỉ được chọn một lần. Gateway giới hạn ba lượt thử tổng cộng và timeout 60 giây mỗi lượt; không có timeout tổng cho case. CLI tự ghi case_received và case_finalized. Trace chứa actor, tool, ref, mã quyết định, không ghi prompt hay nội dung suy luận riêng.

## 4. Evidence lifecycle

EvidenceGateway kiểm response theo schema evidence trước khi gateway trả kết quả. Fetch dùng try_call; kết quả thành công được thêm ref vào observed_refs và emit tool_result_consumed rồi kiểm data là dict. Response found=false vẫn là evidence hợp lệ của việc không tìm thấy entity, không phải lỗi transport.

Output trích ref đã quan sát trong case, bỏ trùng và giới hạn 30. Policy có thêm policy_decided. Verifier kiểm refs thuộc observed_refs và entity thuộc dữ liệu đã nhận. CLI gọi forget_case sau mỗi case, tránh tái dùng evidence chéo case. Package/verify kiểm provenance với audit và key; workflow không đọc audit.

Giới hạn: workflow gom ref đã nhận, chưa có ánh xạ riêng từng claim sang tập evidence tối thiểu; kiểm tập con chưa chứng minh mọi ref đều cần thiết về nghiệp vụ.

## 5. Failure policy

| Failure | Retry và xử lý | Trace / kết quả |
|---|---|---|
| Timeout, 5xx, 429 được phân loại transient | Tối đa 3 lượt tổng cộng; base_delay 0.5s, exponential backoff, max_delay 8s, jitter ±25%, call_timeout 60s | Hết lượt: try_call trả lỗi; handoff báo *_SOURCE_UNAVAILABLE. Thiếu nguồn bắt buộc thì insufficient_evidence, refund 0 |
| Lỗi not_found hoặc sai evidence contract | Không retry; permanent error có negative cache theo key | Không đoán dữ liệu; phân biệt với response hợp lệ found=false |
| Order found=false | Không phải lỗi gateway | ORDER_NOT_FOUND, needs_investigation, confidence 0.2, refund 0 |
| Source conflict | So ba timestamp order/shipment, hỏi data_sources | Policy xác nhận tracking authoritative: selected_source=shipment, CARRIER_TRACKING_AUTHORITATIVE. Nếu thiếu policy: SOURCE_PRIORITY_UNRESOLVED, nhánh giao hàng hạ cấp |
| Thiếu dữ liệu hoặc policy | Không thay bằng lời khách | Nhánh cần nguồn đó trả insufficient_evidence; lỗi nguồn phụ có thể không đổi kết luận nếu nguồn quyết định vẫn đủ |
| Output dự thảo sai invariant | _verified trả False | DOWNGRADED_TO_INSUFFICIENT_EVIDENCE, không giữ tiền hoàn |
| GatewayError thoát solver | Fallback của CLI starter | FALLBACK_TOOL_* và fallback_cases; workflow dùng try_call nên lỗi được xử lý trong case |
| LLM lỗi | Workflow không gọi LLM | Failover và rule fallback chỉ khảo sát trong day24 simulate |

Idempotency key gồm case_id, tool và arguments chuẩn hóa. Gateway cache kết quả, gộp in-flight calls trùng; CLI xóa cache theo case. Ba lượt fault có cache_hits=0 vì workflow không gọi lặp cùng key. Dedup được minh họa riêng trong simulate. CLI fallback_cases=0 không đồng nghĩa không có case bị hạ cấp vì lỗi tool.

## 6. Verification invariants

_verified kiểm case_id; tổng refund_lines bằng recommended_refund_brl; tiền không âm; no_action không có tiền hoàn; action_required có hành động; needs_investigation đi với insufficient_evidence; insufficient_evidence có confidence ≤0.2 và refund 0; confidence trong [0,1]. Entity output thuộc evidence, refund entity_id và party_id hợp lệ, refs không trùng và thuộc observed_refs, tối đa 10 refund lines và 30 refs.

Schema output được CLI kiểm sau solver, không nằm trong _verified. Gateway kiểm evidence schema; package/verify kiểm provenance. Quan hệ giữa party_type, cause và action chủ yếu do từng nhánh xây dựng, chưa có kiểm độc lập đầy đủ. Confidence là hằng số theo nhánh, chưa hiệu chỉnh xác suất bằng tập đánh giá riêng. PASS của verifier/schema chưa chứng minh nghiệp vụ đúng tuyệt đối.

## 7. Reproducibility

Windows PowerShell, Python 3.12.10, CPU, không cần GPU hoặc LLM. CLI xử lý một case tại một thời điểm; tool trong case cũng tuần tự. Workflow không dùng random, nhưng gateway jitter và lỗi server ngẫu nhiên; CLI không truyền seed nên lần fault sau có thể có số retry khác.

Dependency dùng khoảng phiên bản trong pyproject.toml, chưa có lockfile. Phiên bản ghi nhận: mcp 2.3.0, httpx2 2.18.1, jsonschema 4.26.0, python-dotenv 1.2.4, pytest 8.4.2, ruff 0.17.6. Đây là ghi nhận môi trường, chưa pin đầy đủ dependency bắc cầu.

Ba thí nghiệm có workflow_sha 8fe638a7115d, fault ∈ {0, 0.05, 0.2}, latency mặc định 0ms. Commit dự đoán f2b794d59937ab256de5342cac3cb861d1818200 có trước run fault đầu.

```powershell
.\.venv\Scripts\pytest.exe -q
# Terminal server: khởi động lại với từng F = 0, 0.05, 0.2, ví dụ:
.\.venv\Scripts\day24.exe mock-server --fault-rate 0.05
# Terminal làm bài: note phải khớp F của server
.\.venv\Scripts\day24.exe run --note "fault=0.05"
.\.venv\Scripts\day24.exe simulate
# Sau thí nghiệm: khởi động lại server không lỗi, rồi:
.\.venv\Scripts\day24.exe run --note "final"
.\.venv\Scripts\day24.exe validate
.\.venv\Scripts\day24.exe package
.\.venv\Scripts\day24.exe verify --mssv 2A202603991
```

Không công bố key. Nếu thay workflow phải chạy lại final/package, ghi rõ phiên bản khi thí nghiệm lại. Snapshot ở artifacts/fault-experiments phục vụ đối chiếu local. Tệp nộp chính: code, kiến trúc, báo cáo, results/runs.csv, submission/submission.zip.
