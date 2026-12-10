# Báo cáo Day 24 · Track 3 · Pham Ly Ngoc Duc · 2A202603991

Fork: https://github.com/Ducbaynao/K5-L3B-Track3-Day24-PhamLyNgocDuc-2A202603991-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: commit chứa báo cáo này.

Các số dưới đây là **dự đoán**, không phải số đo. Ước lượng lấy baseline `668 requests` từ lần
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
call; số request thực tế và số lỗi cuối cùng có thể khác baseline, nên sẽ đối chiếu bằng
`results/runs.csv` sau thí nghiệm.

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

**Chờ chạy đủ ba điều kiện `fault` và đối chiếu số đo; hiện chưa có kết quả thí nghiệm.**

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`). Các điều kiện fault bên dưới **chưa chạy**; hai run `dev` hiện có không phải
thí nghiệm fault.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy |
| `fault=0.05` | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy |
| `fault=0.2` | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy | Chưa chạy |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? **Chờ số đo ba mức fault.**
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? **Cơ chế retry có thể
  phát sinh thêm server calls; mức chênh lệch sẽ được tính từ các hàng fault sau khi chạy.**
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? **Chờ số đo;
  chưa chạy `fault=0.2`.**

## 2. Naive so với resilient (`day24 simulate`)

**Chưa chạy `day24 simulate`; bổ sung bảng kết quả sau.**

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:
**Chờ kết quả mô phỏng để chọn và đối chiếu kịch bản cụ thể.**

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.
**Chờ bổ sung phân tích evidence/trace sau khi hoàn thành các bước chạy phù hợp.**

### 3.1 Một case `insufficient_evidence`

Chờ bổ sung.

### 3.2 Một case có `data_conflicts`

Chờ bổ sung.

### 3.3 Một case bạn làm sai hoặc không chắc

Chờ bổ sung.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist lịch sử có tình huống refund, trừ tiền trùng và xung đột được bổ sung | Kết quả phản ánh tập dữ liệu bài lab, không đại diện cho hoạt động hiện tại của một sàn thương mại. |
| Lời khiếu nại tiếng Anh được sinh từ mẫu câu | Kết quả phân loại không chứng minh hệ thống hiểu được lời khách tự nhiên, đa ngôn ngữ hoặc diễn đạt mơ hồ. |
| Gateway chạy local và lỗi được tiêm ngẫu nhiên theo `--fault-rate` | Độ bền đo trong các lần gọi mô phỏng; không khẳng định phân bố hay tương quan lỗi giống dịch vụ mạng thực. |
| Scorer so với đáp án có sẵn | Điểm đo mức khớp với bộ đáp án của lab, không thay thế đánh giá của nhân viên hỗ trợ hoặc khách hàng. |

## 5. Ghi nhận hỗ trợ

- AI: Copilot hỗ trợ đọc API/tài liệu, triển khai và kiểm tra workflow, và lập dự đoán retry trước
  thí nghiệm. Dự đoán trong mục 0 là ước lượng, chưa phải kết quả chạy.
- Tài liệu đã đọc: `RULES.md`, `RUBRIC.md`, `docs/GUIDE.md`, `docs/mock-server.md`,
  `docs/resilience.md` và template báo cáo.
- Trao đổi với người khác: chờ tự bổ sung nếu có.

## 6. Bonus (nếu làm)

Chưa triển khai bonus.
