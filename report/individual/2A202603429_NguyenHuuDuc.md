# Báo cáo Day 24 · Track 3 · Nguyễn Hữu Đức · 2A202603429

Fork: https://github.com/ducnguyen2112/K5-L3A-Track3-Day24-NguyenHuuDuc-2A202603429-MCP-A2A-AI-Gateway

## 0. Dự đoán (ghi trước thí nghiệm)

Commit dự đoán: commit đầu tiên thêm tệp báo cáo này, tra bằng `git log --diff-filter=A -- report/individual/2A202603429_NguyenHuuDuc.md`.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Cơ chế |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không có lỗi tiêm; đơn không tồn tại là evidence vắng mặt, không phải lỗi gateway. |
| fault=0.05 | 15–60 | 0–1 | Mỗi lời gọi tối đa 3 attempt; xác suất cả ba đều lỗi là 0.05³. |
| fault=0.2 | 80–250 | 1–8 | Retry hữu hạn; xác suất thất bại mỗi lời gọi là 0.2³; một case cần nhiều lời gọi. |

Các khoảng trên giả định khoảng 350–800 lời gọi cho 100 case; số lời gọi thực tế phụ thuộc routing và evidence. Retry kỳ vọng mỗi lời gọi khoảng p+p²; một case dừng khi tool bắt buộc hết attempt. Không thay đổi dự đoán sau khi có kết quả.

## 1. Thí nghiệm độ bền

Chưa chạy thí nghiệm. Sẽ điền số đo thực tế từ `results/runs.csv` sau khi commit dự đoán.

## 2. Naive so với resilient

Chưa chạy `day24 simulate`; không có số đo để kết luận.

## 3. Phân tích 3 case

Chưa có output; sẽ chọn case từ chính lần chạy cuối, trích evidence do MCP cấp.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả |
|---|---|
| Olist 2016–2018, có tình huống thanh toán/refund sinh thêm | Không suy ra tần suất sự cố hay mức bồi hoàn của sàn hiện tại. |
| Lời khiếu nại tiếng Anh sinh theo mẫu | Routing bằng từ khóa chưa được đánh giá trên lời khách thật, đa ngôn ngữ. |
| Gateway local và lỗi tiêm ngẫu nhiên | Không đo được mất mạng kéo dài, sự cố tương quan giữa dịch vụ hoặc tải vận hành. |
| Scorer đối chiếu đáp án có sẵn | Schema và provenance hợp lệ không đồng nghĩa kết luận đúng nghiệp vụ; cần đánh giá độc lập. |

## 5. Ghi nhận hỗ trợ

Codex hỗ trợ đọc yêu cầu, viết code, thiết kế, chạy kiểm thử và tổng hợp số đo. Tài liệu sử dụng: README.md, RULES.md, RUBRIC.md, SUBMISSION.md, docs/GUIDE.md, docs/mock-server.md, docs/resilience.md và schema công khai trong contracts/. Không có trao đổi với người khác trong phiên làm bài này. Người nộp cần tự đọc, hiểu và giải thích được code theo yêu cầu của coach.

## 6. Bonus

Chưa thực hiện bonus; ưu tiên hoàn thành các yêu cầu bắt buộc.
