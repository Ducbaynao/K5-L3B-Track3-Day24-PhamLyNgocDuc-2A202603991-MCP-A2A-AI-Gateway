# Báo cáo Day 24 · Track 3 · Pham Ly Ngoc Duc · 2A202603991

Fork: https://github.com/Ducbaynao/K5-L3B-Track3-Day24-PhamLyNgocDuc-2A202603991-MCP-A2A-AI-Gateway

Trong bài lab này, tôi xây dựng workflow phối hợp các agent để điều tra 100 khiếu nại
thương mại điện tử dựa trên bằng chứng lấy qua MCP. Tôi đánh giá kết quả xử lý, khả năng
chịu lỗi của gateway và các giới hạn của cách triển khai bằng luật.

## 0. Dự đoán trước thí nghiệm

Tôi đã commit dự đoán tại `f2b794d59937ab256de5342cac3cb861d1818200`, lúc 16:23:35 ngày 10/12/2026 (UTC+7), trước lượt `fault=0` lúc 16:25:55 cùng ngày. Tôi giữ nguyên nội dung dự đoán ban đầu và bổ sung bảng đối chiếu sau thí nghiệm.

Các số dưới đây là **dự đoán**, không phải số đo. Tôi lấy baseline `668 requests` từ lần
`dev` (668 server calls, 0 retries, 0 failures, 0 fallback cases). Giả định số logical requests
gần baseline và mỗi server call có xác suất lỗi độc lập bằng `fault`; gateway thử tối đa 3 lần
tổng cộng. Khi đó số retry kỳ vọng xấp xỉ `668 × (p + p²)`. Số lần gọi MCP lỗi ở cả 3 lượt kỳ vọng
xấp xỉ `668 × p³`; do workflow dùng `try_call` và tự hạ cấp trong case, các lỗi này không được
đếm là CLI `fallback_cases`.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Không có lỗi 503 nên không cần retry; giống cơ chế trong lần chạy `dev`. |
| `fault=0.05` | khoảng 35 | 0 | Retry kỳ vọng khoảng `668 × (0.05 + 0.05²) = 35.1`; lỗi cả 3 lượt kỳ vọng khoảng 0.08 call. Nếu có, `try_call` xử lý trong workflow thay vì ném lỗi lên CLI. |
| `fault=0.2` | khoảng 160 | 0 | Retry kỳ vọng khoảng `668 × (0.2 + 0.2²) = 160.3`; lỗi cả 3 lượt kỳ vọng khoảng 5.34 call. Workflow có thể trả `insufficient_evidence` cho case thiếu nguồn, nhưng đó không tự động là `fallback_cases`. |

Đây là kỳ vọng xác suất, không phải con số chắc chắn. Fault được lấy ngẫu nhiên trên từng server
call; số request thực tế và số lỗi cuối cùng có thể khác baseline. Tôi đối chiếu dự đoán với
`results/runs.csv` sau thí nghiệm như sau.

Đối chiếu dự đoán với kết quả:

| Điều kiện | Dự đoán retries / fallback | Số đo retries / fallback | Đối chiếu |
|---|---:|---:|---|
| `fault=0` | 0 / 0 | 0 / 0 | Khớp. |
| `fault=0.05` | khoảng 35 / 0 | 38 / 0 | Retries cao hơn dự đoán 3; fallback khớp. |
| `fault=0.2` | khoảng 160 / 0 | 168 / 0 | Retries cao hơn dự đoán 8; fallback khớp. |

Tôi nhận thấy sai khác retries phù hợp với fault ngẫu nhiên theo từng server call, không phải tỷ lệ cố định.
Các lỗi cuối sau 3 lượt thử được tính trong `failures`; vì workflow dùng `try_call`, chúng được
xử lý ở cấp agent thay vì làm CLI ghi `fallback_cases`.

## 1. Thí nghiệm độ bền

Tôi chạy ba điều kiện với cùng `workflow_sha` (`8fe638a7115d`) và lấy số đo từ
`results/runs.csv`, gồm các cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`. Tôi giữ nguyên workflow giữa các điều kiện để so sánh tác động của lỗi tiêm.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | `8fe638a7115d` | 668 | 668 | 0 | 0 | 0 |
| `fault=0.05` | `8fe638a7115d` | 668 | 706 | 38 | 1 | 0 |
| `fault=0.2` | `8fe638a7115d` | 668 | 836 | 168 | 5 | 0 |

Từ bảng số đo, tôi rút ra các nhận xét sau:

- Ở `fault=0.05`, 38 retries gồm 2 retry trên 1 logical call hết ba lượt và 36 retry trên các
  logical call cuối cùng thành công. Ở `fault=0.2`, 168 retries gồm 10 retry trên 5 logical call
  hết ba lượt và 158 retry trên các logical call cuối cùng thành công. Số retry này không phải
  số logical call được cứu: một logical call thành công có thể cần một hoặc hai retry.
  Tổng logical call thành công lần lượt là 667/668 và 663/668. Đây là số liệu của hai lần chạy,
  không bảo đảm lần fault ngẫu nhiên sau có cùng kết quả.
- `server_calls - requests` bằng 0 ở `fault=0`, 38 ở `fault=0.05` và 168 ở `fault=0.2`; phần
  chênh lệch đúng bằng `retries`, vì mỗi retry gọi server thêm một lần.
- `fallback_cases` bằng 0 cả ba mức. Đây là số case CLI phải bắt `GatewayError`, không phải tổng
  số case thiếu bằng chứng. Trace/output ở `fault=0` và `fault=0.05` có 9 case
  `insufficient_evidence` do MCP trả order không tồn tại; các case này có evidence `found=false`,
  không phải lỗi fault hay fallback. Ở `fault=0.2`, tổng `insufficient_evidence` là 12: 9 case
  order không tồn tại và 3 case bị workflow hạ cấp do evidence/policy tool không lấy được.
- Ở `fault=0.05`, một tool call hết retry trong case `L3A_MOCK_082`; trace ghi
  `POLICY_SOURCE_UNAVAILABLE`, nhưng vẫn tiêu thụ policy `PAYMENTS` và `REFUND_SLA`, nên kết luận
  `refund_failed` và refund `109.71 BRL` không đổi so với `fault=0`.
- Ở `fault=0.2`, ba call lỗi làm thay đổi kết luận thành `insufficient_evidence`:
  `L3A_MOCK_008` mất policy cần cho overcharge (refund từ `19.06` về `0 BRL`);
  `L3A_MOCK_082` mất policy cần cho failed refund (`109.71` về `0 BRL`); và
  `L3A_MOCK_098` mất payment evidence cho duplicate charge (`46.34` về `0 BRL`). Các trường hợp
  này được workflow hạ cấp qua `try_call`, không phải CLI fallback. Hai lỗi tool còn lại ở
  `L3A_MOCK_041` và `L3A_MOCK_053` ảnh hưởng payment lookup nhưng không đổi kết luận dựa trên
  evidence shipment.
- Mỗi lượt fault tạo 100 outputs và `day24 validate` PASS. Trace có 2236 events ở `fault=0`,
  2234 ở `fault=0.05`, 2229 ở `fault=0.2`; các chênh lệch tương ứng với tool call không có kết quả
  evidence `tool_result_consumed`; policy call thất bại cũng không có `policy_decided`.

## 2. Naive so với resilient (`day24 simulate`)

Tôi chạy `day24 simulate` để so sánh cách xử lý naive và resilient trong 11 kịch bản:

| Kịch bản | Naive (kết quả / calls) | Resilient (kết quả / calls) | Retry | Dedup | LLM |
|---|---|---|---:|---:|---|
| `happy_path` | OK / 4 | OK / 4 | 0 | 0 | — |
| `transient_timeout` | CRASH / 2 | OK / 3 | 1 | 0 | — |
| `server_503_twice` | CRASH / 1 | OK / 4 | 2 | 0 | — |
| `hung_call` | OK / 2 | OK / 3 | 1 | 0 | — |
| `full_outage` | CRASH / 2 | FALLBACK / 4 | 2 | 0 | — |
| `not_found` | CRASH / 1 | FALLBACK / 1 | 0 | 0 | — |
| `bad_response` | CRASH / 2 | FALLBACK / 2 | 0 | 0 | — |
| `duplicate_calls` | OK / 5 | OK / 2 | 0 | 3 | — |
| `llm_primary_down` | CRASH / 1 | OK / 1 | 0 | 0 | secondary |
| `llm_bad_json` | CRASH / 1 | OK / 1 | 0 | 0 | secondary |
| `llm_all_down` | CRASH / 1 | FALLBACK / 1 | 0 | 0 | rule fallback |

Trong `server_503_twice`, tôi quan sát thấy resilient retry hai lần và hoàn tất với 4 server calls, trong khi naive
crash sau call đầu. `RetryPolicy.max_attempts=3` cùng phân loại transient xử lý lỗi tạm thời;
ở `duplicate_calls`, cache idempotency gộp 3 call trùng nên server calls giảm từ 5 xuống 2.

## 3. Phân tích 3 case

Tôi chọn ba case dưới đây để phân tích từ `inputs/`, `outputs/` và `traces/trace.jsonl` của run `final` lúc
16:31:43 ngày 10/12/2026 (UTC+7), workflow SHA `8fe638a7115d`, server không tiêm lỗi.
Tôi trích nguyên ref từ output/trace và đối chiếu thêm dữ liệu chi tiết qua MCP,
không đọc trực tiếp world.json hoặc audit. Tôi chưa có đáp án scorer để khẳng định độ chính xác tuyệt đối.

### 3.1 Không tìm thấy đơn hàng: `L3A_MOCK_007`

Case `L3A_MOCK_007`: khách nói đã trả tiền cho đơn `17730abfa8d9d28e57620c6e99043790`
nhưng không nhận được phản hồi. Order/item-agent gọi `get_order`, tiêu thụ ref
`ev_MOCK_iHew6ZCVDF9vzBKErLTWRLo5FyPe7Nxo`; MCP trả `found=false`.
Agent này còn gọi `get_order_items`; payment-agent, shipment-agent và refund-agent lần lượt
gọi `get_payments`, `get_shipment`, `get_refunds`. Năm ref đều có event tool_result_consumed;
coordinator nhận handoff rồi giao verifier kiểm output.

Tôi giữ kết luận của workflow là `insufficient_evidence`, cause `ORDER_NOT_FOUND`, status `needs_investigation`,
confidence `0.2`, refund `0 BRL`, action `ESCALATE_TO_MANUAL_REVIEW`, bên chịu trách nhiệm
`unknown`. Tôi chưa xác minh được đơn nên chưa thể khẳng định khách trả tiền hay không.
Đây không phải `unsupported_claim`: evidence chỉ chứng minh không tìm thấy đơn trong nguồn
của case, chưa đủ bác bỏ sự kiện trả tiền. Ref found=false vẫn là evidence; run final không
có lỗi gateway và case này không phải CLI fallback. Verifier ghi PASS cho invariant,
không có nghĩa là đã giải quyết được khiếu nại.

### 3.2 Xung đột ngày giao hàng: `L3A_MOCK_021`

Case `L3A_MOCK_021`: khách nói đơn `be8e82214fcaada34c6b645f54e20737` giao trễ 22 ngày,
yêu cầu bồi thường. Tôi sử dụng các evidence quyết định sau trong run final:

| Agent / tool | Ref | Nội dung dùng kết luận |
|---|---|---|
| Order/item / get_order | `ev_MOCK_1T-DR2vd9Ryh4-1IT5ORWJnNllxZKUj6` | Order ghi giao ngày 08/01/2018 lúc 17:35:24 |
| Order/item / get_order_items | `ev_MOCK_Pv4qStyVNUG9B9ZT9uLncaW-pxzt-s2O` | Hạn bàn giao 04/12/2017 lúc 03:31:44, freight 14.10 BRL |
| Shipment / get_shipment | `ev_MOCK_KUGhpGYk1-epd4peENpQMReEvcDSioKn` | Giao 09/01/2018 lúc 19:35:24, hẹn 18/12/2017, bàn giao 29/11/2017 lúc 18:59:01 |
| Policy / get_policy(late_delivery) | `ev_MOCK_K5z7rcDX7u9Lci68kizeJlKOI4E7bfs6` | Luật hoàn freight và phân trách nhiệm theo bàn giao |
| Policy / get_policy(data_sources) | `ev_MOCK_8eWR7hlIpIcXj-nZa5cHag3HbbstvU8i` | Ưu tiên dữ liệu shipment/carrier tracking |

Hai nguồn lệch delivered_at. Workflow ghi data_conflicts với sources `[order, shipment]`,
selected_source `shipment`, resolution_code `CARRIER_TRACKING_AUTHORITATIVE`; policy-agent có
policy_decided cho cả hai policy. Theo ngày lịch của shipment, 09/01/2018 trễ 22 ngày so với
18/12/2017, phù hợp số ngày khách nêu nhưng được xác minh độc lập. Bàn giao 29/11 trước hạn
04/12 theo cả ngày và giờ, nên kết luận `late_delivery_logistics`, trách nhiệm
`logistics_provider` / `carrier_loggi`, confidence `0.9`, refund `14.10 BRL` theo một dòng
`LATE_DELIVERY_FREIGHT`, action `REFUND_FREIGHT_VALUE`. Verifier PASS; mọi ref trên có
tool_result_consumed. Nếu không lấy được data_sources khi hai nguồn lệch, nhánh giao hàng
phải hạ cấp thay vì tự chọn timestamp thuận lợi.

### 3.3 Trường hợp tôi còn chưa chắc chắn: `L3A_MOCK_082`

Case `L3A_MOCK_082`: khách hỏi tiền hoàn cho đơn bị hủy `ec07c952b2e699cd885db38a3c9362f9`.
Refund-agent gọi get_refunds, tiêu thụ `ev_MOCK_AFyi_r9Zi54BqC143qSWgkUXd6RZgoCc`.
Refund `rf_f18a5320bea10016` có amount `109.71 BRL`, status `failed`, failure_reason
`issuer_declined`, requested_at 30/03/2018, expected_by 14/04/2018. Policy-agent gọi
get_policy(refund_sla), ref `ev_MOCK_QwG6-hkbBkqGRou-RRf0ro4b1YC_USyx`, để xác định cách
xử lý failed refund; payment-agent cũng gọi get_payments, ref
`ev_MOCK_kNWFIBMl2aGipHxtUuIfTCoelJaqvVpc`.

Run final kết luận `refund_failed`, cause `REFUND_PROCESSING_FAILED`, trách nhiệm
`payment_provider`, confidence `0.92`, refund `109.71 BRL` với entity_id của refund,
reason `FAILED_REFUND_REISSUE`, action `REISSUE_FAILED_REFUND`. Tổng refund_lines bằng
recommended_refund_brl và verifier PASS. Workflow chỉ đề xuất; không gọi tool thực thi hoàn tiền.

Tôi còn chưa chắc về mức độ đầy đủ của bước kiểm tra trước khi đề xuất hoàn lại tiền:
nhánh này nhận diện failed/error rồi kiểm chuỗi luật trong policy để đề xuất
re-issue toàn bộ. Nó chưa có bước kiểm độc lập rằng khoản failed chưa được một giao dịch
khác hoàn thành hoặc rằng mọi mã failure_reason đều phù hợp re-issue; confidence 0.92 cũng
là hằng số, chưa được hiệu chỉnh bằng đánh giá riêng. Đây là giới hạn của implementation,
chưa phải lỗi nghiệp vụ đã được scorer xác nhận. Tôi dự kiến cải thiện bằng cách đối chiếu các refund
cùng payment_reference, xử lý trạng thái thay thế và kiểm reason theo policy có cấu trúc.

Với chính case này ở `fault=0.2`, snapshot thí nghiệm cho thấy thiếu policy bắt buộc khiến
kết luận hạ xuống insufficient_evidence, confidence 0.2, refund 0; ở final không lỗi là
refund_failed, confidence 0.92, refund 109.71. CLI fallback_cases vẫn 0 ở cả hai điều kiện.
Qua case này, tôi nhận thấy cần đo cả thay đổi kết luận khi đánh giá độ bền, thay vì chỉ dựa
vào số CLI fallback.

## 4. Giới hạn

Tôi thực hiện bài lab trên hệ thống **mô phỏng**, vì vậy tôi giới hạn kết luận theo bốn yếu tố sau:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist lịch sử có tình huống refund, trừ tiền trùng và xung đột được bổ sung | Kết quả phản ánh tập dữ liệu bài lab, không đại diện cho hoạt động hiện tại của một sàn thương mại. |
| Lời khiếu nại tiếng Anh được sinh từ mẫu câu | Kết quả phân loại không chứng minh hệ thống hiểu được lời khách tự nhiên, đa ngôn ngữ hoặc diễn đạt mơ hồ. |
| Gateway chạy local và lỗi được tiêm ngẫu nhiên theo `--fault-rate` | Độ bền đo trong các lần gọi mô phỏng; không khẳng định phân bố hay tương quan lỗi giống dịch vụ mạng thực. |
| Scorer so với đáp án có sẵn | Điểm đo mức khớp với bộ đáp án của lab, không thay thế đánh giá của nhân viên hỗ trợ hoặc khách hàng. |

## 5. Ghi nhận hỗ trợ

- Tôi sử dụng Copilot để hỗ trợ đọc API/tài liệu, triển khai và kiểm tra workflow, và lập dự đoán
  retry trước thí nghiệm. Các dự đoán ở mục 0 là ước lượng được ghi trước khi chạy.
- Tôi tham khảo `RULES.md`, `RUBRIC.md`, `docs/GUIDE.md`, `docs/mock-server.md`,
  `docs/resilience.md` và template báo cáo.
- Tôi sử dụng ChatGPT/Codex để hỗ trợ sắp xếp công việc, đọc code, đối chiếu output/trace và MCP,
  hoàn thiện kiến trúc, phân tích case, chỉnh diễn giải metric retry và kiểm tra gói nộp.

## 6. Bonus

Tôi không thực hiện bonus MCP Apps hoặc AG-UI trong bài nộp này.
