def changed(before, after):
    """Return the indices in after whose row digests are new or changed."""
    before_length = len(before)
    return [
        index
        for index, digest in enumerate(after)
        if index >= before_length or digest != before[index]
    ]
