from .runner import main

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit('Evaluation stopped: ' + str(error)) from None
