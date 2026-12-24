import cv2

# The benchmarks start processes by copying the running one ("fork"). Threads are not copied along,
# so if OpenCV had started any, the copy would wait for them forever.
cv2.setNumThreads(1)
