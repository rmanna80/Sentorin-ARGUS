// Turns camera frames into JPEG off the page's main thread.
//
// The page's own canvas.toBlob waits for the main thread to be idle. When the live view is busy drawing, that wait
// grew from 3 ms to 60-1000 ms and halved the camera rate (measured; docs/VALIDATION-RECORDED-DATA.md). A worker
// has no such wait. Nothing is kept here: each bitmap is closed as soon as it is drawn, and the bytes go straight
// back to the page, which sends them to the local service.
let canvas = null, ctx = null;
onmessage = async (e) => {
  const { id, bitmap, quality } = e.data;
  try {
    if (!canvas || canvas.width !== bitmap.width || canvas.height !== bitmap.height) {
      canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
      ctx = canvas.getContext("2d");
    }
    ctx.drawImage(bitmap, 0, 0);
    bitmap.close();
    const blob = await canvas.convertToBlob({ type: "image/jpeg", quality });
    const buf = await blob.arrayBuffer();
    postMessage({ id, buf }, [buf]);
  } catch (err) {
    postMessage({ id, buf: null });
  }
};
