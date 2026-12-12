import unittest

from ai_factory.pr_scope import analyze


def pr(n, path, **change):
    return dict(number=n, head='a' * 40, base='main', changed_files=1,
                files=[dict(dict(filename=path, status='modified', sha='c' * 40), **change)])


class ScopeTests(unittest.TestCase):
    def review(self, *pulls):
        return analyze(dict(main='b' * 40, blobs={'existing': 'c' * 40}, pulls=pulls))

    def test_disjoint_reviews_and_overlap(self):
        result = self.review(pr(3, 'other'), pr(2, 'same'), pr(1, 'same'))
        self.assertEqual(result['review_waves'], [[1, 3], [2]])
        self.assertEqual(result['reviews'][1]['overlaps'], [1])
        self.assertFalse(result['execution_authorized'])
        self.assertFalse(result['merge_authorized'])

    def test_stacked_and_matching_changes_are_separate(self):
        result = self.review(pr(1, 'existing'), dict(pr(2, 'existing'), base='feature'))
        self.assertEqual(result['review_waves'], [])
        self.assertEqual([r['route'] for r in result['reviews']],
                         ['verify_existing_content', 'check_base_branch'])

    def test_rename_keeps_old_path_and_removal_is_not_a_match(self):
        result = self.review(pr(1, 'existing', status='removed'),
                             pr(2, 'new', status='renamed', previous_filename='existing'))
        self.assertEqual(result['review_waves'], [[1], [2]])

    def test_reject_partial_and_repeated_records(self):
        a = pr(1, 'same')
        for items in [(a, a), (dict(a, changed_files=2),),
                      (dict(a, changed_files=2, files=a['files'] * 2),),
                      (pr(1, 'same', sha=None),)]:
            with self.assertRaises(ValueError):
                self.review(*items)

    def test_review_tasks_hold_stacked_overlaps_and_skip_matching_blobs(self):
        scoped = pr(3, 'different')
        scoped['files'].extend(pr(4, 'existing')['files'])
        scoped['changed_files'] = 2
        data = dict(main='b' * 40, blobs={'existing': 'c' * 40},
                    pulls=[pr(1, 'same'), dict(pr(2, 'same'), base='feature'), scoped])
        result = analyze(data, review_tasks=True)
        self.assertEqual(result['held_overlaps'], [1])
        self.assertEqual([t['number'] for t in result['review_tasks']], [3])
        task = result['review_tasks'][0]
        self.assertEqual(task['compare_paths'], ['different'])
        self.assertFalse(task['execution_authorized'])
        self.assertEqual(task['main'], data['main'])
        self.assertEqual(task['head'], scoped['head'])

    def test_review_task_includes_rename_origin_and_removed_paths(self):
        data = dict(main='b' * 40, blobs={'old': 'c' * 40},
                    pulls=[pr(1, 'new', status='renamed', previous_filename='old'),
                           pr(2, 'deleted', status='removed')])
        result = analyze(data, review_tasks=True)
        self.assertEqual([t['compare_paths'] for t in result['review_tasks']],
                         [['new', 'old'], ['deleted']])
