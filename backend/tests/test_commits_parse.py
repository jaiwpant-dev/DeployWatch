from app.investigation.compare import parse_commits_payload


def test_parse_commits_payload_first_line_only():
    rows = parse_commits_payload(
        [
            {
                "sha": "a" * 40,
                "html_url": "https://example.test/c",
                "commit": {
                    "message": "feat: x\n\nbody",
                    "author": {
                        "name": "Dev",
                        "date": "2027-01-01T00:00:00Z",
                    },
                },
            }
        ]
    )
    assert rows == [
        {
            "sha": "a" * 40,
            "message": "feat: x",
            "author": "Dev",
            "date": "2027-01-01T00:00:00Z",
            "url": "https://example.test/c",
        }
    ]
