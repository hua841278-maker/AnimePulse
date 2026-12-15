"""Move durably accepted manual draft publications to RQ."""
import logging
import time

from publish_queue import dispatch_due


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    log = logging.getLogger(__name__)
    while True:
        count = dispatch_due()
        if count:
            log.info('dispatched_draft_publications=%s', count)
        time.sleep(2)


if __name__ == '__main__':
    main()
