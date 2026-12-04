import pytest

pytest.importorskip('flask')

from evalscope.perf.arguments import Arguments as PerfArguments
from evalscope.perf.plugin.registry import DatasetRegistry
from evalscope.service.app import create_app

PATH_REQUIRED = [
    'custom',
    'custom_multi_turn',
    'embed',
    'embedding',
    'embedding_batch',
    'line_by_line',
    'rerank',
    'trie_custom',
    'workload_trace',
]
PATH_OPTIONAL = [
    'longalpaca',
    'openqa',
    'share_gpt_en',
    'share_gpt_en_multi_turn',
    'share_gpt_zh',
    'share_gpt_zh_multi_turn',
    'swe_smith',
]
ACCEPTS_DATASET_ARGS = [
    'line_by_line',
    'longalpaca',
    'openqa',
    'random_multi_turn',
    'share_gpt_en',
    'share_gpt_en_multi_turn',
    'share_gpt_zh',
    'share_gpt_zh_multi_turn',
    'swe_smith',
    'workload_trace',
]


def list_datasets(tmp_path) -> list:
    """Return the dataset catalogue as the Web API publishes it."""
    app = create_app(outputs=str(tmp_path))
    app.config['TESTING'] = True
    body = app.test_client().get('/api/v1/perf/datasets').get_json()
    assert body['total'] == len(body['datasets'])
    return body['datasets']


def test_perf_datasets_are_the_registered_plugins(tmp_path) -> None:
    names = [entry['name'] for entry in list_datasets(tmp_path)]
    assert sorted(names) == sorted(DatasetRegistry.all_classes())
    assert {'openqa', 'random', 'trie_agentic_coding', 'custom'} <= set(names)


def test_datasets_that_need_a_tokenizer_are_flagged(tmp_path) -> None:
    flagged = {entry['name'] for entry in list_datasets(tmp_path) if entry['requires_tokenizer']}
    assert {
        'random',
        'random_multi_turn',
        'random_vl',
        'trie_agentic_coding',
        'trie_code_qa',
        'trie_office_work',
        'trie_custom',
        'random_embedding',
        'random_embedding_batch',
        'random_rerank',
    } == flagged


def test_dataset_path_usage_is_reported_per_dataset(tmp_path) -> None:
    entries = list_datasets(tmp_path)
    for usage, expected in (('required', PATH_REQUIRED), ('optional', PATH_OPTIONAL)):
        assert {entry['name'] for entry in entries if entry['dataset_path_usage'] == usage} == set(expected)
    # Everything else never reads the path.
    unused = {entry['name'] for entry in entries if entry['dataset_path_usage'] == 'unused'}
    assert unused == set(DatasetRegistry.all_classes()) - set(PATH_REQUIRED) - set(PATH_OPTIONAL)


def test_datasets_that_accept_arguments_are_reported(tmp_path) -> None:
    assert {entry['name'] for entry in list_datasets(tmp_path) if entry['accepts_dataset_args']} == set(ACCEPTS_DATASET_ARGS)


@pytest.mark.parametrize(
    'dataset', ['random', 'random_multi_turn', 'trie_agentic_coding', 'trie_custom', 'random_embedding', 'random_rerank']
)
def test_flagged_datasets_do_fail_without_a_tokenizer(dataset: str) -> None:
    """The flag must not drift from what the plugin enforces."""
    args = PerfArguments(model='mock', url='http://example.test', dataset=dataset, multi_turn=True)
    with pytest.raises((AssertionError, ValueError)):
        DatasetRegistry.get_class(dataset)(args)


@pytest.mark.parametrize('dataset', PATH_REQUIRED)
def test_path_required_datasets_have_no_data_without_a_path(dataset: str) -> None:
    """The flag must not drift from what the plugin enforces."""
    if dataset == 'workload_trace':
        kwargs = {'open_loop': True}  # required by the plugin, and incompatible with multi-turn
    else:
        kwargs = {'multi_turn': dataset != 'custom'}
    args = PerfArguments(model='mock', url='http://example.test', dataset=dataset, **kwargs)
    # Some plugins refuse in the constructor, others when the first message is read.
    with pytest.raises(Exception):
        next(DatasetRegistry.get_class(dataset)(args).build_messages())
