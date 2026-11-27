"""Memory limits shared by everything that produces or transforms page images."""

# ~A2 at 300 dpi: 40 MB as 8-bit grayscale. Rendering, upscaling and image loading all stay
# under this, so one page can never exhaust a worker's memory.
MAX_OCR_PIXELS = 40_000_000
