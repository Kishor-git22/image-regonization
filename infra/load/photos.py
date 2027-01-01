"""Write test photos as a tar file to standard output. run.sh runs this inside the test API's pod (#536).

Generated from the catalogue, two of each view type, and the same in every run. Each is made as small as
the app makes it. Together they must fit in one ConfigMap (1 MiB).
"""

import io
import sys
import tarfile

import cv2
import numpy as np
from artlens_ai import eval as evaluation
from artlens_ai.settings import Settings

PHOTOS, SEED = 14, 909
MAX_TOTAL = 950_000
LONG_SIDE, JPEG_QUALITY = 768, 60  # as in mobile/src/config.ts

settings = Settings()
# The pod only has the API's own limited database user.
settings.postgres_user, settings.postgres_password = settings.api_postgres_user, settings.api_postgres_password
number = total = 0
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as tar:
    for _, _, photo in evaluation.synthetic_queries(settings, PHOTOS, SEED):
        image = cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR)
        scale = min(1.0, LONG_SIDE / max(image.shape[:2]))
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])[1].tobytes()
        if total + len(data) > MAX_TOTAL:
            break
        entry = tarfile.TarInfo(f"{number}.jpg")
        entry.size = len(data)
        tar.addfile(entry, io.BytesIO(data))
        number, total = number + 1, total + len(data)
