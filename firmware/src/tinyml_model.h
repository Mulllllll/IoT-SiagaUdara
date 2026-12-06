// DIBUAT OTOMATIS oleh tools/train_tinyml.py — jangan diedit manual.
// kedalaman=5, ambang=0.10, F1 uji=0.58, data=sintetis
// Fitur (urutan tetap): [0] pm_c, [1] d10, [2] d30, [3] d60, [4] pm24, [5] temp, [6] rh, [7] pres, [8] dp3h, [9] hour_sin, [10] hour_cos
#pragma once
#define SIAGA_N_FEATURES 11
#define SIAGA_P_THRESHOLD 0.10f   // ambang peluang untuk "prakiraan kenaikan" lokal

// Peluang kategori ISPU naik dalam 1–3 jam (0..1).
static inline float siaga_tinyml_predict(const float *f) {
  if (f[4] <= 15.499310f) {
    if (f[4] <= 15.130408f) {
      if (f[0] <= 23.764744f) {
        if (f[4] <= 14.710060f) {
          if (f[7] <= 1013.077759f) {
            return 0.0404f;
          } else {
            return 0.3750f;
          }
        } else {
          if (f[0] <= 16.801743f) {
            return 0.1183f;
          } else {
            return 0.4372f;
          }
        }
      } else {
        if (f[2] <= 6.925654f) {
          if (f[4] <= 14.478567f) {
            return 0.1466f;
          } else {
            return 0.7051f;
          }
        } else {
          return 0.9740f;
        }
      }
    } else {
      if (f[0] <= 17.303158f) {
        if (f[7] <= 1012.406006f) {
          if (f[4] <= 15.301130f) {
            return 0.2154f;
          } else {
            return 0.5266f;
          }
        } else {
          if (f[3] <= 2.842299f) {
            return 0.0000f;
          } else {
            return 0.1250f;
          }
        }
      } else {
        if (f[0] <= 19.898394f) {
          if (f[7] <= 1012.048645f) {
            return 0.8396f;
          } else {
            return 0.4561f;
          }
        } else {
          if (f[0] <= 21.785160f) {
            return 0.9250f;
          } else {
            return 1.0000f;
          }
        }
      }
    }
  } else {
    if (f[0] <= 104.211975f) {
      if (f[0] <= 84.555939f) {
        if (f[4] <= 54.197945f) {
          if (f[0] <= 73.664932f) {
            return 0.0000f;
          } else {
            return 0.0250f;
          }
        } else {
          if (f[4] <= 55.355244f) {
            return 0.6000f;
          } else {
            return 0.0000f;
          }
        }
      } else {
        if (f[5] <= 25.467760f) {
          if (f[4] <= 55.929649f) {
            return 0.7250f;
          } else {
            return 0.0000f;
          }
        } else {
          if (f[8] <= 1.158328f) {
            return 0.0000f;
          } else {
            return 0.0750f;
          }
        }
      }
    } else {
      if (f[4] <= 55.374733f) {
        if (f[4] <= 41.776890f) {
          if (f[0] <= 191.921204f) {
            return 0.0897f;
          } else {
            return 0.8172f;
          }
        } else {
          if (f[9] <= -0.978541f) {
            return 0.5952f;
          } else {
            return 0.9819f;
          }
        }
      } else {
        if (f[4] <= 120.607155f) {
          return 0.0000f;
        } else {
          if (f[4] <= 150.395767f) {
            return 0.8372f;
          } else {
            return 0.0686f;
          }
        }
      }
    }
  }
}
