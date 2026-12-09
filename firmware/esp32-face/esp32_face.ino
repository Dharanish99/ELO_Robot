/*
  ELO / ROBoy Emotion V2 - Pi -> ESP32 vector renderer

  ESP32-S3-WROOM-1 N8R8
  SmartElex 800x480 ST7265 RGB565
  GT911 touch

  UART:
    Pi GPIO14 TX -> ESP32 GPIO48 RX
    Pi GPIO15 RX <- ESP32 GPIO47 TX
    GND -> GND

  UART protocol:
    Pi sends:
      FRAME <sequence> <JSON>\n

    ESP renders exactly one frame, then replies:
      ACK <sequence> RENDER_MS=<ms>\n

  The ACK gives us back-pressure so the Pi cannot flood the ESP32.

  Rendering:
    Face is rendered directly into the currently safe hardware framebuffer
    using Arduino_Canvas. The ESP-IDF RGB driver owns TWO PSRAM framebuffers
    and switches them at the frame boundary to prevent tearing.

  Face scaling:
    Original ROBoy V2:
      760x760 logical face space
      FACE_SCALE = 0.86

    Physical display:
      800x480

    We preserve the original face scale (~654 px) and center it
    horizontally. The logical square extends above/below the
    physical display, preserving the original proportions.
*/

#include <Arduino_GFX_Library.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <math.h>
#include <string.h>
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_panel_rgb.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

// ---------------------------------------------------------------------------
// Display
// ---------------------------------------------------------------------------

static constexpr int16_t TFT_WIDTH  = 800;
static constexpr int16_t TFT_HEIGHT = 480;

static constexpr uint32_t TFT_PCLK_HZ = 20000000;

// ---------------------------------------------------------------------------
// RGB565 colors
// ---------------------------------------------------------------------------

static constexpr uint16_t C_BLACK  = 0x0000;
static constexpr uint16_t C_WHITE  = 0xFFFF;
static constexpr uint16_t C_CYAN   = 0x07FF;
static constexpr uint16_t C_RED    = 0xF800;
static constexpr uint16_t C_GREEN  = 0x07E0;
static constexpr uint16_t C_BLUE   = 0x001F;
static constexpr uint16_t C_YELLOW = 0xFFE0;

// ---------------------------------------------------------------------------
// Display control pins
// ---------------------------------------------------------------------------

#define PIN_DE      7
#define PIN_VSYNC   8
#define PIN_HSYNC   9
#define PIN_PCLK   10

// ---------------------------------------------------------------------------
// Backlight
// ---------------------------------------------------------------------------

#define PIN_BL 1

// ---------------------------------------------------------------------------
// RGB565
//
// Arduino_GFX R0-R4 -> TFT R3-R7
// Arduino_GFX G0-G5 -> TFT G2-G7
// Arduino_GFX B0-B4 -> TFT B3-B7
// ---------------------------------------------------------------------------

#define PIN_R0 11
#define PIN_R1 12
#define PIN_R2 13
#define PIN_R3 14
#define PIN_R4 15

#define PIN_G0 16
#define PIN_G1 17
#define PIN_G2 18
#define PIN_G3 21
#define PIN_G4 38
#define PIN_G5 39

#define PIN_B0 40
#define PIN_B1 41
#define PIN_B2 45
#define PIN_B3 46
#define PIN_B4 42

// ---------------------------------------------------------------------------
// GT911
// ---------------------------------------------------------------------------

#define PIN_TOUCH_SDA 2
#define PIN_TOUCH_SCL 4
#define PIN_TOUCH_IRQ 5
#define PIN_TOUCH_RST 6

static constexpr uint8_t GT911_ADDR_PRIMARY = 0x5D;
static constexpr uint8_t GT911_ADDR_BACKUP  = 0x14;

static constexpr uint16_t GT911_STATUS = 0x814E;
static constexpr uint16_t GT911_POINT1 = 0x8150;

uint8_t gt911Address = 0;
bool touchPresent = false;

// ---------------------------------------------------------------------------
// Pi UART
// ---------------------------------------------------------------------------

#define PI_UART_TX 47
#define PI_UART_RX 48

static constexpr uint32_t PI_UART_BAUD = 460800;

// Large enough for vector JSON frames.
static constexpr size_t UART_LINE_MAX = 8192;

HardwareSerial PiSerial(2);

char uartLine[UART_LINE_MAX];
size_t uartLineLength = 0;
bool uartDiscardLine = false;

// ---------------------------------------------------------------------------
// ROBoy face layout
//
// Original V2 is based on:
//   760x760 logical space
//   FACE_SCALE = 0.86
//
// 760 * 0.86 = 653.6
//
// We use 654 px.
// ---------------------------------------------------------------------------

static constexpr float FACE_SIZE = 654.0f;

static constexpr float FACE_OX =
    (800.0f - FACE_SIZE) * 0.5f;

static constexpr float FACE_OY =
    (480.0f - FACE_SIZE) * 0.5f;

// ---------------------------------------------------------------------------
// RGB panel
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Native ESP-IDF RGB panel with TRUE double framebuffering.
//
// Arduino_GFX's Arduino_ESP32RGBPanel currently creates one framebuffer.
// Here we use esp_lcd directly with two PSRAM framebuffers. Arduino_Canvas
// is retained only as the renderer, and is attached directly to whichever
// hardware framebuffer is currently safe for CPU rendering.
// ---------------------------------------------------------------------------

esp_lcd_panel_handle_t rgbPanelHandle = nullptr;

void *rgbFb0 = nullptr;
void *rgbFb1 = nullptr;

static TaskHandle_t rgbFrameWaitTask = nullptr;

class HardwareCanvas : public Arduino_Canvas
{
public:
    HardwareCanvas(
        int16_t w,
        int16_t h
    )
        : Arduino_Canvas(
            w,
            h,
            nullptr
        )
    {
    }

    ~HardwareCanvas()
    {
        // The framebuffer belongs to esp_lcd, not Arduino_Canvas.
        _framebuffer = nullptr;
    }

    void attachBuffer(
        uint16_t *buffer
    )
    {
        _framebuffer = buffer;
    }
};

HardwareCanvas *gfx = new HardwareCanvas(
    TFT_WIDTH,
    TFT_HEIGHT
);

// ESP-IDF RGB panel callback. It fires when the previously displayed
// framebuffer is safe for the CPU to reuse.
static bool IRAM_ATTR onRgbFrameComplete(
    esp_lcd_panel_handle_t panel,
    const esp_lcd_rgb_panel_event_data_t *event_data,
    void *user_ctx
)
{
    (void)panel;
    (void)event_data;
    (void)user_ctx;

    BaseType_t higherPriorityTaskWoken = pdFALSE;

    if (rgbFrameWaitTask != nullptr)
    {
        vTaskNotifyGiveFromISR(
            rgbFrameWaitTask,
            &higherPriorityTaskWoken
        );
    }

    return higherPriorityTaskWoken == pdTRUE;
}

bool initRgbDoubleBuffer()
{
    esp_lcd_rgb_panel_config_t panelConfig = {};

    panelConfig.clk_src = LCD_CLK_SRC_DEFAULT;

    panelConfig.timings.pclk_hz = TFT_PCLK_HZ;
    panelConfig.timings.h_res = TFT_WIDTH;
    panelConfig.timings.v_res = TFT_HEIGHT;

    panelConfig.timings.hsync_pulse_width = 4;
    panelConfig.timings.hsync_back_porch = 8;
    panelConfig.timings.hsync_front_porch = 8;

    panelConfig.timings.vsync_pulse_width = 4;
    panelConfig.timings.vsync_back_porch = 16;
    panelConfig.timings.vsync_front_porch = 16;

    panelConfig.timings.flags.hsync_idle_low = 1;
    panelConfig.timings.flags.vsync_idle_low = 1;
    panelConfig.timings.flags.pclk_active_neg = 1;
    panelConfig.timings.flags.pclk_idle_high = 0;
    panelConfig.timings.flags.de_idle_high = 0;

    panelConfig.data_width = 16;
    panelConfig.num_fbs = 2;

    // Use two small internal-SRAM DMA bounce buffers. This keeps the RGB
    // DMA reads off PSRAM and prevents horizontal corruption when the CPU
    // is rendering the next frame into the other PSRAM framebuffer.
    panelConfig.bounce_buffer_size_px = 20 * TFT_WIDTH;

    panelConfig.hsync_gpio_num = PIN_HSYNC;
    panelConfig.vsync_gpio_num = PIN_VSYNC;
    panelConfig.de_gpio_num = PIN_DE;
    panelConfig.pclk_gpio_num = PIN_PCLK;
    panelConfig.disp_gpio_num = GPIO_NUM_NC;

    // Arduino_GFX's non-big-endian RGB565 mapping is:
    // data[0..4]   = B0..B4
    // data[5..10]  = G0..G5
    // data[11..15] = R0..R4
    panelConfig.data_gpio_nums[0]  = PIN_B0;
    panelConfig.data_gpio_nums[1]  = PIN_B1;
    panelConfig.data_gpio_nums[2]  = PIN_B2;
    panelConfig.data_gpio_nums[3]  = PIN_B3;
    panelConfig.data_gpio_nums[4]  = PIN_B4;
    panelConfig.data_gpio_nums[5]  = PIN_G0;
    panelConfig.data_gpio_nums[6]  = PIN_G1;
    panelConfig.data_gpio_nums[7]  = PIN_G2;
    panelConfig.data_gpio_nums[8]  = PIN_G3;
    panelConfig.data_gpio_nums[9]  = PIN_G4;
    panelConfig.data_gpio_nums[10] = PIN_G5;
    panelConfig.data_gpio_nums[11] = PIN_R0;
    panelConfig.data_gpio_nums[12] = PIN_R1;
    panelConfig.data_gpio_nums[13] = PIN_R2;
    panelConfig.data_gpio_nums[14] = PIN_R3;
    panelConfig.data_gpio_nums[15] = PIN_R4;

    panelConfig.flags.fb_in_psram = true;
    panelConfig.flags.double_fb = true;
    panelConfig.flags.refresh_on_demand = false;

    esp_err_t err =
        esp_lcd_new_rgb_panel(
            &panelConfig,
            &rgbPanelHandle
        );

    if (err != ESP_OK)
    {
        Serial.printf(
            "[DISPLAY] esp_lcd_new_rgb_panel failed: 0x%X\n",
            (unsigned)err
        );
        return false;
    }

    err =
        esp_lcd_panel_reset(
            rgbPanelHandle
        );

    if (err != ESP_OK)
    {
        Serial.printf(
            "[DISPLAY] panel reset failed: 0x%X\n",
            (unsigned)err
        );
        return false;
    }

    err =
        esp_lcd_panel_init(
            rgbPanelHandle
        );

    if (err != ESP_OK)
    {
        Serial.printf(
            "[DISPLAY] panel init failed: 0x%X\n",
            (unsigned)err
        );
        return false;
    }

    err =
        esp_lcd_rgb_panel_get_frame_buffer(
            rgbPanelHandle,
            2,
            &rgbFb0,
            &rgbFb1
        );

    if (err != ESP_OK || !rgbFb0 || !rgbFb1)
    {
        Serial.printf(
            "[DISPLAY] get double framebuffer failed: 0x%X fb0=%p fb1=%p\n",
            (unsigned)err,
            rgbFb0,
            rgbFb1
        );
        return false;
    }

    Serial.printf(
        "[DISPLAY] Double FB + bounce ready: fb0=%p fb1=%p size=%u bytes each, bounce=%u lines\n",
        rgbFb0,
        rgbFb1,
        (unsigned)(TFT_WIDTH * TFT_HEIGHT * 2),
        20u
    );

    esp_lcd_rgb_panel_event_callbacks_t callbacks = {};
    callbacks.on_frame_buf_complete = onRgbFrameComplete;

    err =
        esp_lcd_rgb_panel_register_event_callbacks(
            rgbPanelHandle,
            &callbacks,
            nullptr
        );

    if (err != ESP_OK)
    {
        Serial.printf(
            "[DISPLAY] callback registration failed: 0x%X\n",
            (unsigned)err
        );
        return false;
    }

    rgbFrameWaitTask = xTaskGetCurrentTaskHandle();

    // The RGB engine starts scanning framebuffer 0. Render the first
    // complete frame into framebuffer 1 so we never modify the live buffer.
    gfx->attachBuffer(
        (uint16_t *)rgbFb1
    );

    // Canvas begin only allocates its buffer when it is null. Because the
    // hardware buffer is already attached, this does not allocate another
    // 768 KB canvas framebuffer.
    if (!gfx->begin(GFX_SKIP_OUTPUT_BEGIN))
    {
        Serial.println(
            "[DISPLAY] HardwareCanvas begin FAILED."
        );
        return false;
    }

    return true;
}

// Present the framebuffer currently attached to gfx. The ESP-IDF RGB driver
// switches the DMA link at a safe frame boundary. We then wait until the old
// framebuffer is released before rendering into it again.
bool presentCurrentFrame()
{
    if (!rgbPanelHandle)
    {
        return false;
    }

    // Remove any stale completion notification.
    ulTaskNotifyTake(
        pdTRUE,
        0
    );

    esp_err_t err =
        esp_lcd_panel_draw_bitmap(
            rgbPanelHandle,
            0,
            0,
            TFT_WIDTH,
            TFT_HEIGHT,
            gfx->getFramebuffer()
        );

    if (err != ESP_OK)
    {
        Serial.printf(
            "[DISPLAY] draw_bitmap failed: 0x%X\n",
            (unsigned)err
        );
        return false;
    }

    // Wait until the framebuffer that was previously displayed is safe to
    // reuse. This is the synchronization step that prevents tearing.
    ulTaskNotifyTake(
        pdTRUE,
        portMAX_DELAY
    );

    return true;
}

void switchToOtherFramebuffer()
{
    uint16_t *current =
        gfx->getFramebuffer();

    if (current == (uint16_t *)rgbFb0)
    {
        gfx->attachBuffer(
            (uint16_t *)rgbFb1
        );
    }
    else
    {
        gfx->attachBuffer(
            (uint16_t *)rgbFb0
        );
    }
}

// ---------------------------------------------------------------------------
// Face transform helpers
// ---------------------------------------------------------------------------

inline int16_t nx(float x)
{
    return (int16_t)lroundf(
        FACE_OX + x * FACE_SIZE
    );
}

inline int16_t ny(float y)
{
    return (int16_t)lroundf(
        FACE_OY + y * FACE_SIZE
    );
}

inline int16_t ns(float v)
{
    int16_t value =
        (int16_t)lroundf(
            v * FACE_SIZE
        );

    if (value < 1) {
        value = 1;
    }

    return value;
}

// ---------------------------------------------------------------------------
// Polygon fill using scanlines
// ---------------------------------------------------------------------------

void fillPolygon(
    JsonArrayConst points,
    uint16_t color
)
{
    const int n = (int)points.size();

    if (
        n < 3 ||
        n > 96
    ) {
        return;
    }

    int16_t minY =
        TFT_HEIGHT - 1;

    int16_t maxY = 0;

    float px[96];
    float py[96];

    // Read points
    for (
        int i = 0;
        i < n;
        ++i
    )
    {
        JsonArrayConst p =
            points[i].as<JsonArrayConst>();

        if (
            p.isNull() ||
            p.size() < 2
        ) {
            return;
        }

        px[i] =
            p[0].as<float>();

        py[i] =
            p[1].as<float>();

        int16_t y =
            ny(py[i]);

        if (y < minY) {
            minY = y;
        }

        if (y > maxY) {
            maxY = y;
        }
    }

    minY =
        constrain(
            minY,
            0,
            TFT_HEIGHT - 1
        );

    maxY =
        constrain(
            maxY,
            0,
            TFT_HEIGHT - 1
        );

    float intersections[96];

    // Scan every horizontal row.
    for (
        int y = minY;
        y <= maxY;
        ++y
    )
    {
        int count = 0;

        for (
            int i = 0;
            i < n;
            ++i
        )
        {
            int j =
                (i + 1) % n;

            float x0 =
                nx(px[i]);

            float y0 =
                ny(py[i]);

            float x1 =
                nx(px[j]);

            float y1 =
                ny(py[j]);

            if (
                (y0 <= y && y1 > y) ||
                (y1 <= y && y0 > y)
            )
            {
                float x =
                    x0 +
                    (y - y0) *
                    (x1 - x0) /
                    (y1 - y0);

                if (count < 96) {
                    intersections[count++] =
                        x;
                }
            }
        }

        // Sort intersections.
        for (
            int i = 1;
            i < count;
            ++i
        )
        {
            float key =
                intersections[i];

            int j =
                i - 1;

            while (
                j >= 0 &&
                intersections[j] > key
            )
            {
                intersections[j + 1] =
                    intersections[j];

                --j;
            }

            intersections[j + 1] =
                key;
        }

        // Fill pairs.
        for (
            int i = 0;
            i + 1 < count;
            i += 2
        )
        {
            int x0 =
                constrain(
                    (int)ceilf(
                        intersections[i]
                    ),
                    0,
                    TFT_WIDTH - 1
                );

            int x1 =
                constrain(
                    (int)floorf(
                        intersections[i + 1]
                    ),
                    0,
                    TFT_WIDTH - 1
                );

            if (
                x1 >= x0
            )
            {
                gfx->drawFastHLine(
                    x0,
                    y,
                    x1 - x0 + 1,
                    color
                );
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Thick line
// ---------------------------------------------------------------------------

void thickLine(
    float x0,
    float y0,
    float x1,
    float y1,
    float thickness,
    uint16_t color
)
{
    int16_t ax =
        nx(x0);

    int16_t ay =
        ny(y0);

    int16_t bx =
        nx(x1);

    int16_t by =
        ny(y1);

    int16_t t =
        ns(thickness);

    int16_t r =
        (int16_t)(t / 2);

    if (r < 1) {
        r = 1;
    }

    gfx->drawLine(
        ax,
        ay,
        bx,
        by,
        color
    );

    gfx->fillCircle(
        ax,
        ay,
        r,
        color
    );

    gfx->fillCircle(
        bx,
        by,
        r,
        color
    );
}

// ---------------------------------------------------------------------------
// Quadratic Bezier
// ---------------------------------------------------------------------------

void quadCurve(
    float p0x,
    float p0y,
    float p1x,
    float p1y,
    float p2x,
    float p2y,
    float thickness,
    uint16_t color,
    int samples = 48
)
{
    float prevX =
        p0x;

    float prevY =
        p0y;

    for (
        int i = 1;
        i <= samples;
        ++i
    )
    {
        float u =
            (float)i / samples;

        float m =
            1.0f - u;

        float x =
            m * m * p0x +
            2.0f * m * u * p1x +
            u * u * p2x;

        float y =
            m * m * p0y +
            2.0f * m * u * p1y +
            u * u * p2y;

        thickLine(
            prevX,
            prevY,
            x,
            y,
            thickness,
            color
        );

        prevX = x;
        prevY = y;
    }
}

// ---------------------------------------------------------------------------
// Arc
// ---------------------------------------------------------------------------

void arcCurve(
    float cx,
    float cy,
    float r,
    float a0,
    float a1,
    float thickness,
    uint16_t color,
    int samples = 48
)
{
    float span =
        a1 - a0;

    if (span < 0.0f) {
        span += 2.0f * PI;
    }

    float prevX =
        cx + r * cosf(a0);

    float prevY =
        cy - r * sinf(a0);

    for (
        int i = 1;
        i <= samples;
        ++i
    )
    {
        float a =
            a0 +
            span *
            ((float)i / samples);

        float x =
            cx +
            r * cosf(a);

        float y =
            cy -
            r * sinf(a);

        thickLine(
            prevX,
            prevY,
            x,
            y,
            thickness,
            color
        );

        prevX = x;
        prevY = y;
    }
}

// ---------------------------------------------------------------------------
// Ellipse fill
// ---------------------------------------------------------------------------

void fillEllipse(
    float cx,
    float cy,
    float rx,
    float ry,
    uint16_t color
)
{
    const int samples = 48;

    float points[48][2];

    for (
        int i = 0;
        i < samples;
        ++i
    )
    {
        float a =
            2.0f *
            PI *
            (float)i /
            samples;

        points[i][0] =
            cx +
            rx * cosf(a);

        points[i][1] =
            cy +
            ry * sinf(a);
    }

    int16_t minY =
        TFT_HEIGHT - 1;

    int16_t maxY = 0;

    for (
        int i = 0;
        i < samples;
        ++i
    )
    {
        int16_t y =
            ny(points[i][1]);

        if (y < minY) {
            minY = y;
        }

        if (y > maxY) {
            maxY = y;
        }
    }

    minY =
        constrain(
            minY,
            0,
            TFT_HEIGHT - 1
        );

    maxY =
        constrain(
            maxY,
            0,
            TFT_HEIGHT - 1
        );

    float inter[48];

    for (
        int y = minY;
        y <= maxY;
        ++y
    )
    {
        int count = 0;

        for (
            int i = 0;
            i < samples;
            ++i
        )
        {
            int j =
                (i + 1) % samples;

            float x0 =
                nx(points[i][0]);

            float y0 =
                ny(points[i][1]);

            float x1 =
                nx(points[j][0]);

            float y1 =
                ny(points[j][1]);

            if (
                (y0 <= y && y1 > y) ||
                (y1 <= y && y0 > y)
            )
            {
                inter[count++] =
                    x0 +
                    (y - y0) *
                    (x1 - x0) /
                    (y1 - y0);
            }
        }

        // Sort.
        for (
            int i = 1;
            i < count;
            ++i
        )
        {
            float key =
                inter[i];

            int j =
                i - 1;

            while (
                j >= 0 &&
                inter[j] > key
            )
            {
                inter[j + 1] =
                    inter[j];

                --j;
            }

            inter[j + 1] =
                key;
        }

        // Fill.
        for (
            int i = 0;
            i + 1 < count;
            i += 2
        )
        {
            int x0 =
                constrain(
                    (int)ceilf(
                        inter[i]
                    ),
                    0,
                    TFT_WIDTH - 1
                );

            int x1 =
                constrain(
                    (int)floorf(
                        inter[i + 1]
                    ),
                    0,
                    TFT_WIDTH - 1
                );

            if (
                x1 >= x0
            )
            {
                gfx->drawFastHLine(
                    x0,
                    y,
                    x1 - x0 + 1,
                    color
                );
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Heart
// ---------------------------------------------------------------------------

void drawHeart(
    float cx,
    float cy,
    float scale,
    uint16_t color
)
{
    JsonDocument d;

    JsonArray points =
        d.to<JsonArray>();

    for (
        int i = 0;
        i <= 40;
        ++i
    )
    {
        float t =
            (float)i /
            40.0f *
            2.0f *
            PI;

        float hx =
            16.0f *
            powf(
                sinf(t),
                3.0f
            );

        float hy =
            13.0f * cosf(t)
            - 5.0f * cosf(2.0f * t)
            - 2.0f * cosf(3.0f * t)
            - cosf(4.0f * t);

        JsonArray p =
            points.add<JsonArray>();

        p.add(
            cx +
            (hx / 17.0f) *
            scale
        );

        p.add(
            cy -
            (hy / 17.0f) *
            scale
        );
    }

    fillPolygon(
        points,
        color
    );
}

// ---------------------------------------------------------------------------
// JSON point
// ---------------------------------------------------------------------------

bool pointFrom(
    JsonVariantConst value,
    float &x,
    float &y
)
{
    JsonArrayConst p =
        value.as<JsonArrayConst>();

    if (
        p.isNull() ||
        p.size() < 2
    )
    {
        return false;
    }

    x =
        p[0].as<float>();

    y =
        p[1].as<float>();

    return true;
}

// ---------------------------------------------------------------------------
// ELO Face V3 / Experiment-3 renderer
//
// The Pi computes the original Experiment-3 animation state.  The ESP32 only
// rasterizes it.  This keeps the proven RGB double-buffer/bounce-buffer
// display pipeline unchanged while replacing the old 8-emotion hard-coded
// eye vocabulary with the Experiment-3 circle<->pill geometry.
// ---------------------------------------------------------------------------

static char activeEmotion[32] = "settle";
static float ex3OpenL = 1.0f;
static float ex3OpenR = 1.0f;
static float ex3LookXL = 0.0f;
static float ex3LookYL = 0.0f;
static float ex3LookXR = 0.0f;
static float ex3LookYR = 0.0f;
static float ex3ScaleL = 1.0f;
static float ex3ScaleR = 1.0f;
static float ex3FaceAlpha = 1.0f;
static int ex3BlushAlpha = 0;

static constexpr float EX3_BASE_RADIUS_PX = 85.0f;
static constexpr float EX3_LEFT_BASE_X_PX = 270.0f;
static constexpr float EX3_RIGHT_BASE_X_PX = 530.0f;
static constexpr float EX3_BASE_Y_PX = 240.0f;
static constexpr float EX3_MIN_OPEN_RATIO = 0.06f;
static constexpr float EX3_SQUASH_WIDTH_EXPANSION = 0.12f;

// Experiment-3 works in the physical 800x480 canvas; unlike the old ROBoy
// face, these coordinates are not remapped into the 654px square.
inline int16_t ex3x(float px)
{
    return (int16_t)lroundf(px);
}

inline int16_t ex3y(float py)
{
    return (int16_t)lroundf(py);
}

uint16_t ex3Gray565(float alpha)
{
    alpha = constrain(alpha, 0.0f, 1.0f);
    uint8_t v = (uint8_t)lroundf(255.0f * alpha);
    return ((v >> 3) << 11) | ((v >> 2) << 5) | (v >> 3);
}

uint16_t ex3Pink565(float alpha)
{
    alpha = constrain(alpha, 0.0f, 1.0f);
    const float r0 = 255.0f;
    const float g0 = 160.0f;
    const float b0 = 185.0f;
    uint8_t r = (uint8_t)lroundf(r0 * alpha);
    uint8_t g = (uint8_t)lroundf(g0 * alpha);
    uint8_t b = (uint8_t)lroundf(b0 * alpha);
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3);
}

void ex3DrawEye(
    float baseX,
    float baseY,
    float openAmount,
    float lookX,
    float lookY,
    float scale,
    float faceAlpha
)
{
    openAmount = constrain(openAmount, 0.0f, 1.0f);
    scale = constrain(scale, 0.5f, 1.5f);
    faceAlpha = constrain(faceAlpha, 0.0f, 1.0f);
    if (faceAlpha <= 0.001f)
        return;

    float cx = baseX + lookX;
    float cy = baseY + lookY;

    float squashFactor = 1.0f - openAmount;
    float wMultiplier = 1.0f + squashFactor * EX3_SQUASH_WIDTH_EXPANSION;
    float width = 2.0f * EX3_BASE_RADIUS_PX * scale * wMultiplier;
    float hRatio = EX3_MIN_OPEN_RATIO +
                   (1.0f - EX3_MIN_OPEN_RATIO) * openAmount;
    float height = 2.0f * EX3_BASE_RADIUS_PX * scale * hRatio;

    int16_t x = (int16_t)lroundf(cx - width * 0.5f);
    int16_t y = (int16_t)lroundf(cy - height * 0.5f);
    int16_t w = (int16_t)lroundf(width);
    int16_t h = (int16_t)lroundf(height);

    if (w < 2) w = 2;
    if (h < 2) h = 2;

    int16_t maxW = TFT_WIDTH - x;
    int16_t maxH = TFT_HEIGHT - y;
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (w > maxW) w = maxW;
    if (h > maxH) h = maxH;
    if (w <= 0 || h <= 0)
        return;

    int16_t radius = h / 2;
    if (radius > w / 2) radius = w / 2;

    gfx->fillRoundRect(
        x,
        y,
        w,
        h,
        radius,
        ex3Gray565(faceAlpha)
    );
}

void ex3DrawBlush(float x, float y, float alpha)
{
    if (alpha <= 0.5f)
        return;

    // Match the original Experiment-3 48x12 rounded cheek capsules.
    const int16_t bw = 48;
    const int16_t bh = 12;
    int16_t bx = (int16_t)lroundf(x - bw * 0.5f);
    int16_t by = (int16_t)lroundf(y + 115.0f - bh * 0.5f);

    gfx->fillRoundRect(
        bx,
        by,
        bw,
        bh,
        bh / 2,
        ex3Pink565(alpha / 255.0f)
    );
}

void ex3DrawSleepZ(
    float x,
    float y,
    int size,
    int alpha
)
{
    alpha = constrain(alpha, 0, 255);
    int textSize = 2;
    if (size >= 24) textSize = 4;
    else if (size >= 21) textSize = 3;

    gfx->setTextSize(textSize);
    gfx->setTextColor(ex3Gray565(alpha / 255.0f));
    gfx->setCursor((int16_t)lroundf(x), (int16_t)lroundf(y));
    gfx->print("z");
}

void ex3DrawIntroText(JsonObjectConst intro)
{
    const char *txt = intro["t"] | "";
    int alpha = intro["a"] | 0;
    bool cursor = (intro["c"] | 0) != 0;

    if (!txt || txt[0] == '\0' || alpha <= 0)
        return;

    const int textSize = 4;
    const int charW = 6 * textSize;
    const int textH = 8 * textSize;
    int len = (int)strlen(txt);
    int extra = cursor ? charW : 0;
    int totalW = len * charW + extra;
    int x = (TFT_WIDTH - totalW) / 2;
    int y = (TFT_HEIGHT - textH) / 2;

    // Keep the period pink exactly like the original design.
    gfx->setTextSize(textSize);
    gfx->setTextColor(ex3Gray565(alpha / 255.0f));

    for (int i = 0; i < len; ++i)
    {
        char ch = txt[i];
        if (ch == '.')
            gfx->setTextColor(ex3Pink565(alpha / 255.0f));
        else
            gfx->setTextColor(ex3Gray565(alpha / 255.0f));

        gfx->setCursor(x + i * charW, y);
        gfx->write(ch);
    }

    if (cursor)
    {
        gfx->setTextColor(ex3Gray565(alpha / 255.0f));
        gfx->setCursor(x + len * charW, y);
        gfx->print("|");
    }
}

void renderExperiment3Face(JsonDocument &doc)
{
    JsonObjectConst root = doc.as<JsonObjectConst>();
    const char *seg = root["seg"] | "settle";
    strncpy(activeEmotion, seg, sizeof(activeEmotion) - 1);
    activeEmotion[sizeof(activeEmotion) - 1] = '\0';

    JsonArrayConst l = root["l"].as<JsonArrayConst>();
    JsonArrayConst r = root["r"].as<JsonArrayConst>();

    ex3OpenL = l.size() > 0 ? (l[0] | 1.0f) : 1.0f;
    ex3LookXL = l.size() > 1 ? (l[1] | 0.0f) : 0.0f;
    ex3LookYL = l.size() > 2 ? (l[2] | 0.0f) : 0.0f;
    ex3ScaleL = l.size() > 3 ? (l[3] | 1.0f) : 1.0f;

    ex3OpenR = r.size() > 0 ? (r[0] | 1.0f) : 1.0f;
    ex3LookXR = r.size() > 1 ? (r[1] | 0.0f) : 0.0f;
    ex3LookYR = r.size() > 2 ? (r[2] | 0.0f) : 0.0f;
    ex3ScaleR = r.size() > 3 ? (r[3] | 1.0f) : 1.0f;

    ex3FaceAlpha = root["fa"] | 1.0f;
    ex3BlushAlpha = root["b"] | 0;

    gfx->fillScreen(C_BLACK);

    // Core Experiment-3 face: two independent rounded shapes.
    ex3DrawEye(
        EX3_LEFT_BASE_X_PX,
        EX3_BASE_Y_PX,
        ex3OpenL,
        ex3LookXL,
        ex3LookYL,
        ex3ScaleL,
        ex3FaceAlpha
    );
    ex3DrawEye(
        EX3_RIGHT_BASE_X_PX,
        EX3_BASE_Y_PX,
        ex3OpenR,
        ex3LookXR,
        ex3LookYR,
        ex3ScaleR,
        ex3FaceAlpha
    );

    // Original Experiment-3 cute blush envelope.
    ex3DrawBlush(EX3_LEFT_BASE_X_PX + ex3LookXL,
                 EX3_BASE_Y_PX + ex3LookYL,
                 (float)ex3BlushAlpha);
    ex3DrawBlush(EX3_RIGHT_BASE_X_PX + ex3LookXR,
                 EX3_BASE_Y_PX + ex3LookYR,
                 (float)ex3BlushAlpha);

    // Floating sleep particles from the Pi-side effect engine.
    JsonArrayConst z = root["z"].as<JsonArrayConst>();
    for (JsonArrayConst p : z)
    {
        if (p.size() < 4) continue;
        ex3DrawSleepZ(
            p[0] | 0.0f,
            p[1] | 0.0f,
            p[2] | 22,
            p[3] | 0
        );
    }

    // Intro text sits on top of the black background while the face is faded in.
    JsonObjectConst intro = root["i"].as<JsonObjectConst>();
    if (!intro.isNull())
        ex3DrawIntroText(intro);
}

// ---------------------------------------------------------------------------
// Mouth renderer
// ---------------------------------------------------------------------------

void drawMouth(
    JsonObjectConst m
)
{
    const char *shape =
        m["s"] |
        "capsule";

    float cx =
        m["cx"] |
        0.5f;

    float cy =
        m["cy"] |
        0.65f;

    float w =
        m["w"] |
        0.2f;

    float h =
        m["h"] |
        0.0f;

    float th =
        m["th"] |
        0.022f;

    // -----------------------------------------------------------------------
    // Simple line
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "line"
        ) == 0 ||
        strcmp(
            shape,
            "capsule"
        ) == 0
    )
    {
        thickLine(
            cx - w / 2.0f,
            cy,
            cx + w / 2.0f,
            cy,
            th,
            C_WHITE
        );

        return;
    }

    // -----------------------------------------------------------------------
    // Smile
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "smile"
        ) == 0
    )
    {
        quadCurve(
            cx - w / 2.0f,
            cy,
            cx,
            cy + h,
            cx + w / 2.0f,
            cy,
            th,
            C_WHITE
        );

        return;
    }

    // -----------------------------------------------------------------------
    // Frown
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "frown"
        ) == 0
    )
    {
        quadCurve(
            cx - w / 2.0f,
            cy,
            cx,
            cy - h,
            cx + w / 2.0f,
            cy,
            th,
            C_WHITE
        );

        return;
    }

    // -----------------------------------------------------------------------
    // Open
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "open"
        ) == 0
    )
    {
        fillEllipse(
            cx,
            cy,
            w / 2.0f,
            h / 2.0f,
            C_WHITE
        );

        return;
    }

    // -----------------------------------------------------------------------
    // Open smile
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "open_smile"
        ) == 0
    )
    {
        JsonDocument d;

        JsonArray poly =
            d.to<JsonArray>();

        // Top quadratic
        for (
            int i = 0;
            i <= 24;
            ++i
        )
        {
            float u =
                (float)i /
                24.0f;

            float mm =
                1.0f - u;

            float p0x =
                cx - w / 2.0f;

            float p0y =
                cy;

            float p1x =
                cx;

            float p1y =
                cy - h * 0.05f;

            float p2x =
                cx + w / 2.0f;

            float p2y =
                cy;

            float x =
                mm * mm * p0x +
                2.0f * mm * u * p1x +
                u * u * p2x;

            float y =
                mm * mm * p0y +
                2.0f * mm * u * p1y +
                u * u * p2y;

            JsonArray p =
                poly.add<JsonArray>();

            p.add(x);
            p.add(y);
        }

        // Bottom quadratic
        for (
            int i = 1;
            i <= 24;
            ++i
        )
        {
            float u =
                (float)i /
                24.0f;

            float mm =
                1.0f - u;

            float p2x =
                cx + w / 2.0f;

            float p2y =
                cy;

            float p3x =
                cx;

            float p3y =
                cy + h * 1.85f;

            float p0x =
                cx - w / 2.0f;

            float p0y =
                cy;

            float x =
                mm * mm * p2x +
                2.0f * mm * u * p3x +
                u * u * p0x;

            float y =
                mm * mm * p2y +
                2.0f * mm * u * p3y +
                u * u * p0y;

            JsonArray p =
                poly.add<JsonArray>();

            p.add(x);
            p.add(y);
        }

        fillPolygon(
            poly,
            C_WHITE
        );

        return;
    }

    // -----------------------------------------------------------------------
    // Wavy / curl
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "wavy"
        ) == 0 ||
        strcmp(
            shape,
            "curl"
        ) == 0
    )
    {
        float amp =
            m["amp"] |
            0.0f;

        float waves =
            m["waves"] |
            1.0f;

        float phase =
            m["phase"] |
            0.0f;

        float prevX =
            cx - w / 2.0f;

        float prevY =
            cy +
            amp *
            sinf(phase);

        for (
            int i = 1;
            i <= 60;
            ++i
        )
        {
            float u =
                (float)i /
                60.0f;

            float x =
                cx -
                w / 2.0f +
                u * w;

            float y =
                cy +
                amp *
                sinf(
                    phase +
                    u * PI * waves
                );

            thickLine(
                prevX,
                prevY,
                x,
                y,
                th,
                C_WHITE
            );

            prevX = x;
            prevY = y;
        }

        return;
    }

    // -----------------------------------------------------------------------
    // Polygon
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "polygon"
        ) == 0 ||
        strcmp(
            shape,
            "poly"
        ) == 0
    )
    {
        JsonArrayConst poly =
            m["poly"]
            .as<JsonArrayConst>();

        if (
            !poly.isNull()
        )
        {
            fillPolygon(
                poly,
                C_WHITE
            );
        }

        return;
    }

    // -----------------------------------------------------------------------
    // Quadratic curve
    // -----------------------------------------------------------------------

    if (
        strcmp(
            shape,
            "quad_curve"
        ) == 0
    )
    {
        float p0x;
        float p0y;
        float p1x;
        float p1y;
        float p2x;
        float p2y;

        bool ok =
            pointFrom(
                m["p0"],
                p0x,
                p0y
            ) &&
            pointFrom(
                m["p1"],
                p1x,
                p1y
            ) &&
            pointFrom(
                m["p2"],
                p2x,
                p2y
            );

        if (ok)
        {
            quadCurve(
                p0x,
                p0y,
                p1x,
                p1y,
                p2x,
                p2y,
                th,
                C_WHITE
            );
        }
    }
}

// ---------------------------------------------------------------------------
// Text overlay
// ---------------------------------------------------------------------------

void drawOverlay(
    JsonObjectConst o
)
{
    const char *text =
        o["txt"] |
        "?";

    float x =
        o["x"] |
        0.5f;

    float y =
        o["y"] |
        0.5f;

    float sizeNorm =
        o["sz"] |
        0.08f;

    int alpha =
        o["a"] |
        255;

    // Approximate alpha using grayscale.
    uint8_t a =
        (uint8_t)constrain(
            alpha,
            0,
            255
        );

    uint16_t r =
        (uint16_t)(a >> 3);

    uint16_t g =
        (uint16_t)(a >> 2);

    uint16_t b =
        (uint16_t)(a >> 3);

    uint16_t color =
        (r << 11) |
        (g << 5) |
        b;

    int textPx =
        (int)ns(sizeNorm);

    if (textPx < 6) {
        textPx = 6;
    }

    int textScale =
        textPx / 8;

    if (textScale < 1) {
        textScale = 1;
    }

    gfx->setTextSize(
        textScale
    );

    gfx->setTextColor(
        color
    );

    int16_t bx;
    int16_t by;

    uint16_t bw;
    uint16_t bh;

    gfx->getTextBounds(
        text,
        0,
        0,
        &bx,
        &by,
        &bw,
        &bh
    );

    gfx->setCursor(
        nx(x) -
            (int16_t)(bw / 2),
        ny(y) -
            (int16_t)(bh / 2)
    );

    gfx->print(
        text
    );
}

// ---------------------------------------------------------------------------
// Mouth visibility
// ---------------------------------------------------------------------------

bool mouthEnabled(
    const char *emotion
)
{
    return
        strcmp(
            emotion,
            "excited"
        ) == 0 ||

        strcmp(
            emotion,
            "surprised"
        ) == 0 ||

        strcmp(
            emotion,
            "disgusted"
        ) == 0 ||

        strcmp(
            emotion,
            "fearful"
        ) == 0;
}

// ---------------------------------------------------------------------------
// Render complete face
// ---------------------------------------------------------------------------

void renderFace(
    JsonDocument &doc
)
{
    renderExperiment3Face(doc);

    // Experiment-3 is intentionally eye-only. The legacy mouth/overlay
    // renderers remain in this source for reference, but are not called.
    presentCurrentFrame();
    switchToOtherFramebuffer();
}
// ---------------------------------------------------------------------------
// GT911 I2C read
// ---------------------------------------------------------------------------

bool gt911Read(
    uint16_t reg,
    uint8_t *data,
    size_t len
)
{
    if (
        !gt911Address
    )
    {
        return false;
    }

    Wire.beginTransmission(
        gt911Address
    );

    Wire.write(
        (uint8_t)(reg >> 8)
    );

    Wire.write(
        (uint8_t)(reg & 0xFF)
    );

    if (
        Wire.endTransmission(false) != 0
    )
    {
        return false;
    }

    uint8_t got =
        Wire.requestFrom(
            gt911Address,
            (uint8_t)len,
            (bool)true
        );

    if (
        got != len
    )
    {
        while (
            Wire.available()
        )
        {
            Wire.read();
        }

        return false;
    }

    for (
        size_t i = 0;
        i < len;
        ++i
    )
    {
        if (
            !Wire.available()
        )
        {
            return false;
        }

        data[i] =
            Wire.read();
    }

    return true;
}

// ---------------------------------------------------------------------------
// GT911 write
// ---------------------------------------------------------------------------

bool gt911WriteByte(
    uint16_t reg,
    uint8_t value
)
{
    if (
        !gt911Address
    )
    {
        return false;
    }

    Wire.beginTransmission(
        gt911Address
    );

    Wire.write(
        (uint8_t)(reg >> 8)
    );

    Wire.write(
        (uint8_t)(reg & 0xFF)
    );

    Wire.write(
        value
    );

    return
        Wire.endTransmission() == 0;
}

// ---------------------------------------------------------------------------
// GT911 reset/address selection
// ---------------------------------------------------------------------------

void gt911Reset(
    uint8_t address
)
{
    pinMode(
        PIN_TOUCH_RST,
        OUTPUT
    );

    pinMode(
        PIN_TOUCH_IRQ,
        OUTPUT
    );

    if (
        address ==
        GT911_ADDR_BACKUP
    )
    {
        digitalWrite(
            PIN_TOUCH_IRQ,
            HIGH
        );
    }
    else
    {
        digitalWrite(
            PIN_TOUCH_IRQ,
            LOW
        );
    }

    digitalWrite(
        PIN_TOUCH_RST,
        LOW
    );

    delay(15);

    digitalWrite(
        PIN_TOUCH_RST,
        HIGH
    );

    delay(60);

    pinMode(
        PIN_TOUCH_IRQ,
        INPUT
    );

    delay(20);
}

// ---------------------------------------------------------------------------
// Detect GT911
// ---------------------------------------------------------------------------

bool detectGT911()
{
    // Primary address
    gt911Reset(
        GT911_ADDR_PRIMARY
    );

    Wire.beginTransmission(
        GT911_ADDR_PRIMARY
    );

    if (
        Wire.endTransmission() == 0
    )
    {
        gt911Address =
            GT911_ADDR_PRIMARY;

        return true;
    }

    // Backup address
    gt911Reset(
        GT911_ADDR_BACKUP
    );

    Wire.beginTransmission(
        GT911_ADDR_BACKUP
    );

    if (
        Wire.endTransmission() == 0
    )
    {
        gt911Address =
            GT911_ADDR_BACKUP;

        return true;
    }

    gt911Address = 0;

    return false;
}

// ---------------------------------------------------------------------------
// Process touch
// ---------------------------------------------------------------------------

void processTouch()
{
    if (
        !touchPresent
    )
    {
        return;
    }

    uint8_t status =
        0;

    if (
        !gt911Read(
            GT911_STATUS,
            &status,
            1
        )
    )
    {
        return;
    }

    if (
        !(status & 0x80)
    )
    {
        return;
    }

    uint8_t count =
        status & 0x0F;

    if (
        count == 0
    )
    {
        gt911WriteByte(
            GT911_STATUS,
            0
        );

        return;
    }

    uint8_t point[4];

    if (
        !gt911Read(
            GT911_POINT1,
            point,
            4
        )
    )
    {
        return;
    }

    uint16_t x =
        ((uint16_t)point[1] << 8) |
        point[0];

    uint16_t y =
        ((uint16_t)point[3] << 8) |
        point[2];

    gt911WriteByte(
        GT911_STATUS,
        0
    );

    // Discard obvious corrupt coordinates.
    if (
        x >= TFT_WIDTH ||
        y >= TFT_HEIGHT
    )
    {
        return;
    }

    PiSerial.printf(
        "TOUCH %u %u %u\n",
        x,
        y,
        count
    );
}

// ---------------------------------------------------------------------------
// Process one complete UART line
// ---------------------------------------------------------------------------

void processLine(
    char *line
)
{
    if (
        line[0] == '\0'
    )
    {
        return;
    }

    // --------------------------------------------------------------
    // PING
    // --------------------------------------------------------------

    if (
        strcmp(
            line,
            "PING"
        ) == 0
    )
    {
        PiSerial.println(
            "PONG"
        );

        return;
    }

    // --------------------------------------------------------------
    // INFO
    // --------------------------------------------------------------

    if (
        strcmp(
            line,
            "INFO"
        ) == 0
    )
    {
        PiSerial.printf(
            "INFO ESP32_S3 ROBoy DISPLAY=%ux%u TOUCH=%s GT911=0x%02X BAUD=%lu FACE_SIZE=%.0f\n",
            TFT_WIDTH,
            TFT_HEIGHT,
            touchPresent
                ? "OK"
                : "FAIL",
            gt911Address,
            PI_UART_BAUD,
            FACE_SIZE
        );

        return;
    }

    // --------------------------------------------------------------
    // CLEAR
    // --------------------------------------------------------------

    if (
        strcmp(
            line,
            "CLEAR"
        ) == 0
    )
    {
        gfx->fillScreen(
            C_BLACK
        );

        presentCurrentFrame();
        switchToOtherFramebuffer();

        PiSerial.println(
            "OK CLEAR"
        );

        return;
    }

    // --------------------------------------------------------------
    // FRAME
    //
    // Expected:
    //
    // FRAME 123 {"e":"happy",...}
    // --------------------------------------------------------------

    if (
        strncmp(
            line,
            "FRAME ",
            6
        ) == 0
    )
    {
        char *seqText =
            line + 6;

        char *space =
            strchr(
                seqText,
                ' '
            );

        if (
            !space
        )
        {
            PiSerial.println(
                "ERROR BAD_FRAME_HEADER"
            );

            return;
        }

        *space = '\0';

        uint32_t seq =
            strtoul(
                seqText,
                nullptr,
                10
            );

        char *json =
            space + 1;

        static JsonDocument frameDoc;

        frameDoc.clear();

        DeserializationError err =
            deserializeJson(
                frameDoc,
                json
            );

        if (
            err
        )
        {
            Serial.printf(
                "[FRAME] JSON error seq=%lu: %s\n",
                (unsigned long)seq,
                err.c_str()
            );

            PiSerial.printf(
                "NACK %lu JSON\n",
                (unsigned long)seq
            );

            return;
        }

        uint32_t start =
            millis();

        renderFace(
            frameDoc
        );

        uint32_t elapsed =
            millis() - start;

        PiSerial.printf(
            "ACK %lu RENDER_MS=%lu\n",
            (unsigned long)seq,
            (unsigned long)elapsed
        );

        return;
    }

    // --------------------------------------------------------------
    // Unknown command
    // --------------------------------------------------------------

    PiSerial.println(
        "ERROR UNKNOWN_COMMAND"
    );
}

// ---------------------------------------------------------------------------
// UART receive
// ---------------------------------------------------------------------------

void processUART()
{
    while (
        PiSerial.available()
    )
    {
        char c =
            (char)PiSerial.read();

        // ----------------------------------------------------------
        // Currently discarding oversized packet.
        // ----------------------------------------------------------

        if (
            uartDiscardLine
        )
        {
            if (
                c == '\n'
            )
            {
                uartDiscardLine = false;
                uartLineLength = 0;
            }

            continue;
        }

        // ----------------------------------------------------------
        // Complete line
        // ----------------------------------------------------------

        if (
            c == '\n'
        )
        {
            uartLine[
                uartLineLength
            ] = '\0';

            processLine(
                uartLine
            );

            uartLineLength = 0;

            continue;
        }

        // Ignore CR.
        if (
            c == '\r'
        )
        {
            continue;
        }

        // ----------------------------------------------------------
        // Add character to buffer
        // ----------------------------------------------------------

        if (
            uartLineLength <
            UART_LINE_MAX - 1
        )
        {
            uartLine[
                uartLineLength++
            ] = c;
        }
        else
        {
            uartLineLength = 0;

            uartDiscardLine = true;

            Serial.println(
                "[UART] Oversized line discarded."
            );
        }
    }
}

// ---------------------------------------------------------------------------
// Backlight
// ---------------------------------------------------------------------------

void initBacklight()
{
    pinMode(
        PIN_BL,
        OUTPUT
    );

#if defined(ESP_ARDUINO_VERSION_MAJOR) && \
    ESP_ARDUINO_VERSION_MAJOR >= 3

    bool attached =
        ledcAttach(
            PIN_BL,
            5000,
            8
        );

    if (
        attached
    )
    {
        // ~78%
        ledcWrite(
            PIN_BL,
            200
        );
    }
    else
    {
        digitalWrite(
            PIN_BL,
            HIGH
        );
    }

#else

    const uint8_t channel =
        7;

    ledcSetup(
        channel,
        5000,
        8
    );

    ledcAttachPin(
        PIN_BL,
        channel
    );

    ledcWrite(
        channel,
        200
    );

#endif
}

// ---------------------------------------------------------------------------
// Setup
// ---------------------------------------------------------------------------

void setup()
{
    Serial.begin(
        115200
    );

    delay(1000);

    Serial.println();
    Serial.println(
        "==============================================="
    );

    Serial.println(
        " ELO / ROBoy V2 VECTOR DISPLAY CONTROLLER"
    );

    Serial.println(
        "==============================================="
    );

    // --------------------------------------------------------------
    // Face geometry
    // --------------------------------------------------------------

    Serial.printf(
        "[FACE] size=%.1f origin=(%.1f,%.1f)\n",
        FACE_SIZE,
        FACE_OX,
        FACE_OY
    );

    // --------------------------------------------------------------
    // Backlight
    // --------------------------------------------------------------

    initBacklight();

    Serial.println(
        "[BL] Backlight initialized."
    );

    // --------------------------------------------------------------
    // I2C
    // --------------------------------------------------------------

    Wire.begin(
        PIN_TOUCH_SDA,
        PIN_TOUCH_SCL,
        400000
    );

    Serial.printf(
        "[I2C] SDA=%d SCL=%d\n",
        PIN_TOUCH_SDA,
        PIN_TOUCH_SCL
    );

    // --------------------------------------------------------------
    // GT911
    // --------------------------------------------------------------

    touchPresent =
        detectGT911();

    Serial.printf(
        "[GT911] %s at 0x%02X\n",
        touchPresent
            ? "READY"
            : "NOT DETECTED",
        gt911Address
    );

    // --------------------------------------------------------------
    // Display
    // --------------------------------------------------------------

    Serial.println(
        "[DISPLAY] Initializing..."
    );

    if (
        !initRgbDoubleBuffer()
    )
    {
        Serial.println(
            "[DISPLAY] Double-buffer initialization FAILED."
        );

        while (true)
        {
            delay(1000);
        }
    }

    gfx->fillScreen(
        C_BLACK
    );

    gfx->setTextColor(
        C_WHITE
    );

    gfx->setTextSize(
        2
    );

    gfx->setCursor(
        20,
        20
    );

    gfx->println(
        "ELO / ROBoy V2"
    );

    gfx->setCursor(
        20,
        50
    );

    gfx->println(
        "Waiting for Raspberry Pi..."
    );

    presentCurrentFrame();
    switchToOtherFramebuffer();

    Serial.println(
        "[DISPLAY] READY (DOUBLE FB + PSRAM-SAFE BOUNCE)."
    );

    // --------------------------------------------------------------
    // UART
    //
    // IMPORTANT:
    // setRxBufferSize() must be called before begin().
    // --------------------------------------------------------------

    PiSerial.setRxBufferSize(
        16384
    );

    PiSerial.begin(
        PI_UART_BAUD,
        SERIAL_8N1,
        PI_UART_RX,
        PI_UART_TX
    );

    Serial.printf(
        "[UART] TX=GPIO%d RX=GPIO%d baud=%lu\n",
        PI_UART_TX,
        PI_UART_RX,
        PI_UART_BAUD
    );

    delay(200);

    // One-shot startup announcement.
    PiSerial.println(
        "ESP_READY"
    );

    Serial.println(
        "[SYSTEM] READY"
    );
}

// ---------------------------------------------------------------------------
// Loop
// ---------------------------------------------------------------------------

void loop()
{
    // UART takes priority because a complete FRAME must be serviced
    // before the Pi's next frame arrives.
    processUART();

    // Touch remains independent of incoming frames.
    processTouch();

    delay(1);
}