import logging
import time

from db import RecordStore
from storage import FileStore

logger = logging.getLogger(__name__)

def cleanup_pass(records: RecordStore, files: FileStore, now: int) -> int:
    num_deleted = 0
    for stored_name in records.delete_expired(now):
        try:
            if files.delete(stored_name):
                num_deleted += 1
            else:
                logger.warning("No such file as %s", stored_name)
        except Exception as e:
            logger.warning("Could not process %s: %s", stored_name, e)
    return num_deleted

def run_cleanup(records: RecordStore, files: FileStore) -> None:
    deleted = cleanup_pass(records, files, int(time.time()))
    if deleted:
        logger.info("Cleanup removed %d expired file(s)", deleted)
