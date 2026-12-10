"""Short startup buffer for streamed PCM playback."""
import asyncio


async def collect_audio_batch(queue, first, *, target_bytes, wait_seconds, turn_done, interrupted):
    """Gather queued PCM and optionally wait briefly before the first write."""
    chunk, first_packet_at = first
    batch = bytearray(chunk)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_seconds
    while len(batch) < target_bytes:
        if interrupted():
            return None
        try:
            chunk, packet_at = queue.get_nowait()
        except asyncio.QueueEmpty:
            remaining = deadline - loop.time()
            if remaining <= 0 or (turn_done is not None and turn_done.is_set()):
                break
            # Do not pull a new turn's packet across an interrupt while waiting.
            await asyncio.sleep(min(0.015, remaining))
        else:
            batch.extend(chunk)
            if first_packet_at is None:
                first_packet_at = packet_at
    return (batch, first_packet_at) if not interrupted() else None
