# Robot Object Detection Models (`robot/models/`)

Default detector: **SSD-MobileNet V1, quantized uint8, 300×300, COCO**.

- **File:** `models/detect.tflite` (`4,183,312` bytes)
- **Expected SHA-256:** `e4b118e5e4531945de2e659742c7c590f7536f8d0ed26d135abcfe83b4779d13` (stored in `detect.tflite.sha256` and verified at runtime against `hardware.toml`)
- **Labels:** `models/labels.txt`
- **Source:** [TensorFlow TFLite Zoo (`coco_ssd_mobilenet_v1_1.0_quant_2018_06_29.zip`)](https://storage.googleapis.com/download.tensorflow.org/models/tflite/coco_ssd_mobilenet_v1_1.0_quant_2018_06_29.zip)

If `detect.tflite` is ever removed or corrupted, restore and verify it from `robot/` with:

```bash
./download_model.sh
sha256sum -c models/detect.tflite.sha256
```
