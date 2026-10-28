# AGM AG32 Dev-Kit — Netlist & Schematic Reference

Kết quả khảo sát dev-kit AGM AG32VF303CCT6 bằng VOM (đo thông mạch), dùng làm thiết kế tham chiếu cho RTUtap. Mọi dòng trong các bảng dưới đây là số liệu đo được; phần suy luận hoặc chưa dò ra được tách riêng ở mục Điểm chưa xác minh.

## Khối 1 — Nguồn

| Linh kiện | Kết nối đo được | Ghi chú |
| --- | --- | --- |
| U1 — cổng USB 6 chân (silk POWER) | 2× GND, 2× VBUS 5V, 2 chân tín hiệu còn lại | xem mục Điểm chưa xác minh |
| R1, R2 | mỗi chân tín hiệu của U1 → GND | 5.1k, không đi tới chân nào của chip |
| C1 | VBUS → GND | tụ lọc, giá trị chưa đọc được |
| U2 — AMS1117-3.3 (mã in S2514) | VBUS 5V vào → 3.3V ra, có GND | LDO tuyến tính, vỏ 4 chân (3 trái + 1 phải) |
| L1 | nằm trên đường 3.3V | cuộn lọc |
| C2, C7 | GND → hai đầu L1 | tạo mạng lọc pi C–L–C |

3.3V ra khỏi U2 đi qua mạng lọc pi C2–L1–C7 rồi mới phân phối cho cả board. U2 là AMS1117-3.3 vỏ SOT-223 chuẩn: GND – VOUT(3.3V) – VIN(5V), tab = VOUT.

## Khối 2 — Dao động & VBAT

| Linh kiện | Kết nối | Ghi chú |
| --- | --- | --- |
| X1 — thạch anh 8 MHz | PIN\_5 (OSC\_IN), PIN\_6 (OSC\_OUT) | 2 chân vỏ → GND |
| C5 | PIN\_5 → GND | tụ tải |
| C6 | PIN\_6 → GND | tụ tải |
| X2 — thạch anh 32.768 kHz (mã A132L) | PIN\_3 (OSC32\_IN), PIN\_4 (OSC32\_OUT) | thạch anh RTC |
| C3, C4 | hai chân X2 → GND | tụ tải RTC |
| X3 — oscillator 4 chân (mã FT 50000) | 1 chân → 3.3V, 1 chân → GND, 1 chân → PIN\_2 (IO\_RTC), 1 chân chưa dò ra | chân chưa dò là chân Enable; không có tụ đi kèm |
| PIN\_1 (VBAT) | → 3.3V | không có pin/supercap riêng |
| C8, C9 | đặt sát PIN\_1 → GND | lọc VBAT |
| C11 | cùng net PIN\_1, đặt xa | tụ bulk |

## Khối 3 — Reset & Boot

| Linh kiện | Kết nối | Ghi chú |
| --- | --- | --- |
| SW1 | đầu 1 → PIN\_7 (NRST); đầu 2 → C15 ∥ R12 → GND | nút reset active-low |
| R7 | 3.3V → PIN\_7 | pull-up NRST |
| C15 ∥ R12 | đầu 2 của SW1 → GND | mạng chống dội; giá trị chưa đo |
| R5 | PIN\_20 (IO\_BOOT1) → GND | pull-down, BOOT1 = 0 |
| PIN\_44 (BOOT0) | → chân jumper ngoài | kéo lên 3.3V để vào bootloader UART |
| C13 | PIN\_24 (VDD33) → GND | decoupling |
| C14 | PIN\_36 (VDD33) → GND | decoupling |

## Khối 4 — Jack nạp/debug 10 chân (DAP-Link)

| Chân jack | Tên | Nối tới | Ghi chú |
| --- | --- | --- | --- |
| 1 | TCK | PIN\_37 (IO\_JTCK) |  |
| 2 | GND | GND |  |
| 3 | TDO | không nối |  |
| 4 | VCC3 | 3.3V |  |
| 5 | TMS | PIN\_34 (IO\_JTMS) |  |
| 6 | TX | PIN\_30 (IO\_UART0\_TX) | R9 pull-up lên 3.3V, mã 103, đo 9.8k |
| 7 | RX | PIN\_31 (IO\_UART0\_RX) | R8 pull-up lên 3.3V, 10k |
| 8 | nCS/5V | để trống |  |
| 9 | TDI | không nối |  |
| 10 | nRESET | để trống | NRST chỉ nối SW1 + R7 |

Jack chỉ dùng 2-wire (TCK + TMS). Chân PIN\_38 (JTDI) và PIN\_39 (JTDO) của chip không ra jack mà được kéo ra hai chân jumper riêng trên board. Chân 10 (nRESET) của jack bỏ trống — đây là chủ ý, vì nối nRESET xuống GND sẽ ép DAP-Link sang chế độ USB Blaster thay vì CMSIS-DAP.

## Khối 5 — Cổng USB1 (data)

| Linh kiện | Kết nối | Ghi chú |
| --- | --- | --- |
| USB1 — Type-C 12 chân | thứ tự dò được: GND, VBUS, CC1, (chưa rõ), D−, D+, D−, D+, CC2, (chưa rõ), VBUS, GND | 2 vị trí chưa xác định |
| R6, R13 | CC1 → GND, CC2 → GND | 5.1k (mã 512), Rd báo thiết bị |
| D− | PIN\_32 (IO\_USBDM) | nối thẳng |
| D+ | PIN\_33 (IO\_USBDP) | nối thẳng |

Không có trở nối tiếp trên D±, không có IC chống ESD, không có trở kéo lên 1.5k trên D+. AG32 xử lý toàn bộ phần này bên trong.

## Khối 6 — LED & nút nhấn

| Linh kiện | Kết nối | Ghi chú |
| --- | --- | --- |
| LED2 + R14 | PIN\_28 | LED user |
| LED3 + R15 | PIN\_27 | LED user |
| LED4 + R17 | PIN\_26 | LED user |
| LED5 + R19 | PIN\_25 | LED user |
| R16 | 3.3V → PIN\_29 | pull-up SW2 |
| SW2 | PIN\_29 → C18 ∥ R18 → GND | dùng cùng mạng chống dội như SW1 |

## Khối 7 — Flash ngoài U6 (giao tiếp Quad-SPI)

| Chân U6 | PIN AG32 | Vai trò QSPI |
| --- | --- | --- |
| /CS | PIN\_43 | Chip select |
| CLK | PIN\_41 | Clock |
| SI | PIN\_40 (IO\_JNTRST) | IO0 |
| SO | PIN\_45 | IO1 |
| /WP | PIN\_46 | IO2 |
| /HOLD | PIN\_42 | IO3 |
| GND | PIN\_47 (VSS33) |  |
| VCC | 3.3V |  |

Cả bốn đường dữ liệu đều đi về chip, không chân nào bị cột cứng lên 3.3V — nghĩa là dev-kit đi dây cho chế độ Quad-SPI chứ không phải SPI thường. RTUtap phải chép đúng sáu đường này và dùng flash hỗ trợ QSPI. PIN\_40 (JNTRST) bị dùng làm IO0 nên JTAG chỉ còn 2-wire — khớp với Khối 4. PIN\_44 (BOOT0) đi ra jumper nạp serial, không thuộc flash.

## Bản đồ chân AG32 LQFP-48 trên dev-kit

| PIN | Tên datasheet | Dùng làm gì trên dev-kit |
| --- | --- | --- |
| 1 | VBAT | 3.3V + C8, C9, C11 |
| 2 | IO\_RTC | ngõ ra X3 |
| 3 | OSC32\_IN | X2 + C3 |
| 4 | OSC32\_OUT | X2 + C4 |
| 5 | OSC\_IN | X1 + C5 |
| 6 | OSC\_OUT | X1 + C6 |
| 7 | NRST | SW1 + R7 |
| 8 | VSSA | chưa khảo sát |
| 9 | VDDA | chưa khảo sát |
| 10–19 | PA0–PA5, ADC\_IN6–9 | chưa khảo sát |
| 20 | IO\_BOOT1 | R5 → GND |
| 21, 22 | IO | chưa khảo sát |
| 23 | VSS33 | GND |
| 24 | VDD33 | 3.3V + C13 |
| 25 | IO | LED5 + R19 |
| 26 | IO | LED4 + R17 |
| 27 | IO | LED3 + R15 |
| 28 | IO | LED2 + R14 |
| 29 | IO | SW2 + R16 |
| 30 | IO\_UART0\_TX | jack chân 6 + R9 10k pull-up |
| 31 | IO\_UART0\_RX | jack chân 7 + R8 10k pull-up |
| 32 | IO\_USBDM | USB1 D− |
| 33 | IO\_USBDP | USB1 D+ |
| 34 | IO\_JTMS | jack chân 5 |
| 35 | IO | chưa khảo sát |
| 36 | VDD33 | 3.3V + C14 |
| 37 | IO\_JTCK | jack chân 1 |
| 38 | IO\_JTDI | jumper riêng trên board |
| 39 | IO\_JTDO | jumper riêng trên board |
| 40 | IO\_JNTRST | U6 SI — QSPI IO0 |
| 41 | IO | U6 CLK |
| 42 | IO | U6 /HOLD — QSPI IO3 |
| 43 | IO | U6 /CS |
| 44 | BOOT0 | jumper nạp serial |
| 45 | IO | U6 SO — QSPI IO1 |
| 46 | IO | U6 /WP — QSPI IO2 |
| 47 | VSS33 | GND (cấp GND cho U6) |
| 48 | VDD33 | chưa kiểm tra tụ decoupling |

## Danh sách linh kiện

| Ký hiệu | Loại | Giá trị | Nguồn giá trị |
| --- | --- | --- | --- |
| U (MCU) | AG32VF303CCT6, LQFP-48 | — | đọc trên chip |
| U2 | AMS1117-3.3, 4 chân | 3.3V | mã in S2514 |
| U6 | Flash QSPI, 8 chân | dung lượng chưa rõ | mã mờ, đọc được "…2514", nghi dòng BY25Q |
| X1 | thạch anh | 8 MHz | in trên vỏ |
| X2 | thạch anh | 32.768 kHz | mã A132L |
| X3 | oscillator | chưa rõ | mã FT 50000 |
| R1, R2 | trở | 5.1k | đọc mã |
| R6, R13 | trở | 5.1k | mã 512 |
| R8, R9 | trở | 10k | mã 103, đo 9.8k |
| R5, R7, R12, R16, R18 | trở | chưa đo |  |
| R14, R15, R17, R19 | trở hạn dòng LED | chưa đo |  |
| C1–C9, C11, C13–C15, C18 | tụ | chưa đo được |  |
| L1 | cuộn cảm | chưa đo |  |

Đo tụ khi còn hàn trên board cho số sai vì các nhánh song song, nên con số "0.03nF" ghi được lúc khảo sát không dùng được. Khi dựng lại dùng giá trị thông dụng: 100nF decoupling, 10µF bulk, 20pF tụ tải thạch anh 8MHz, 12.5pF cho 32.768kHz.

## Điểm chưa xác minh

1. **Hai chân tín hiệu của U1** — ghi nhận là D±, nhưng cả hai chỉ nối 5.1k xuống GND và không đi tới chân nào của chip. Chân dữ liệu mà không về MCU thì vô dụng, còn 5.1k xuống GND là đúng cách cấu hình CC1/CC2 của Type-C. Nếu là CC thì U1 là cổng chỉ lấy nguồn.
2. **Chân Enable của X3** — chưa dò được nối đi đâu. Nếu thả nổi thì X3 không chạy.
3. **VDDA (PIN\_9) và VSSA (PIN\_8)** — chưa khảo sát. Cần biết có lọc riêng hay nối thẳng 3.3V.
4. **PIN\_48 (VDD33)** — chưa kiểm tra có tụ decoupling riêng không.
5. **Mã U6** — chưa đọc đủ, chưa biết dung lượng.
6. **Giá trị R12 và R18** — quyết định nút nhấn có kéo được chân xuống mức thấp hay không.
7. **VBUS của U1 và USB1** — chưa biết có nối chung hay tách rời, tức chưa biết có cấp nguồn được qua USB1 không.
8. **PIN\_10–19, 21, 22, 35** — chưa khảo sát.

## Khác biệt so với schematic RTUtap hiện tại

| Hạng mục | RTUtap hiện tại | Dev-kit | Xử lý |
| --- | --- | --- | --- |
| Flash ngoài | không có | U6 QSPI, 6 đường về chip | thêm vào |
| **PIN\_41** | **RS485 DE/RE** | **QSPI CLK của U6** | **xung đột — dời DE/RE sang PIN\_29** |
| JNTRST (PIN\_40) | để trống | QSPI IO0 | đổi theo dev-kit |
| Header JTAG | 7 chân, có NRST | jack 10 chân, 2-wire, chân 10 bỏ trống | sửa |
| Trở 22Ω trên D± | có | không có | bỏ |
| Pull-up 1.5k trên D+ | footprint DNP | không có | bỏ |
| USBLC6 (ESD) | có | không có | giữ lại cho sản phẩm |
| UART0 | chưa có pull-up | R8, R9 10k lên 3.3V | thêm |
| NRST | pull-up + tụ | thêm R12 song song tụ | thêm |
| Đường 3.3V | chỉ tụ | lọc pi C2–L1–C7 | thêm ferrite + tụ |
