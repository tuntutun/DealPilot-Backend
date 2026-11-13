"""Adapter for the algorithm's page/overlay goal checks, including older deployments."""


def page_matches(assessment, expected, platform=None):
    import algorithm_loader  # Select the configured algorithm before importing it.
    from dealpilot_algorithm.workflow import AlgorithmWorkflow
    checker = getattr(AlgorithmWorkflow, '_page_matches', None)
    if checker:
        return checker(assessment, expected, platform)
    return (bool(assessment.get('page_loaded')) and assessment.get('page_type') == expected
            and (not platform or assessment.get('platform') == platform))
