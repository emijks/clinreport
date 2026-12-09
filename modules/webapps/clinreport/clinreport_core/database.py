"""Data sources: the OpenCRAVAT SQLite, the Russian annotation sheet and Postgres.

Ported from clinreport/database.py without pandas (it only served the sheet
download and Postgres I/O), so the module installs into any OpenCRAVAT Python.
VariantSource also reads the Note column of OpenCRAVAT >= 2.3.1 (base__note_variant).
"""

from __future__ import annotations

import csv
import io
import os
import sqlite3
import ssl
import urllib.request
from urllib.parse import quote, urlsplit

RU_ANNOTATIONS_URL = 'https://docs.google.com/spreadsheets/d/1Zj_Gw-TolcoKljqfk4eCrQ1hyhlZDs44UOZbFTVTfes'
ANNOTATIONS_CA_FILE_ENV = 'CLINREPORT_ANNOTATIONS_CA_FILE'
RU_ANNOTATIONS_SHEETS = {'omim': '0', 'secondary': '706494431'}


def _open_annotations(url, timeout):
    cafile = os.environ.get(ANNOTATIONS_CA_FILE_ENV)
    scheme = urlsplit(url).scheme if isinstance(url, str) else url.type
    if not cafile or scheme != 'https':
        return urllib.request.urlopen(url, timeout=timeout)

    context = ssl.create_default_context()
    try:
        context.load_verify_locations(cafile=cafile)
    except OSError as exc:
        raise OSError(f'Не удалось загрузить PEM-файл из {ANNOTATIONS_CA_FILE_ENV}: {exc}') from exc
    return urllib.request.urlopen(url, timeout=timeout, context=context)


def _read_sheet(url: str, timeout: int) -> dict:
    """CSV -> {column: {first-column value: cell}}, like pandas read_csv(index_col=0).to_dict().

    Empty cells are skipped, so a lookup falls back to the OpenCRAVAT value
    instead of returning an empty string.
    """
    with _open_annotations(url, timeout) as response:
        text = response.read().decode('utf-8')
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return {}
    header = rows[0]
    table = {column: {} for column in header[1:]}
    for row in rows[1:]:
        if not row:
            continue
        for column, value in zip(header[1:], row[1:]):
            if value != '':
                table[column][row[0]] = value
    return table


def get_ru_annotations(timeout: int = 10) -> dict:
    return {
        name: _read_sheet(f'{RU_ANNOTATIONS_URL}/export?format=csv&gid={gid}', timeout)
        for name, gid in RU_ANNOTATIONS_SHEETS.items()
    }


class Database:
    """Postgres "ReportedVariants" table (sqlalchemy + psycopg2 are optional deps)."""

    TABLE = 'ReportedVariants'
    REQUIRED_KEYS = ('user', 'pass', 'host', 'port', 'name')

    def __init__(self, db_creds: dict, url: str | None = None):
        self.db_creds = db_creds
        self.url = url or (
            f'postgresql+psycopg2://'
            f'{db_creds["user"]}:{quote(db_creds["pass"])}@{db_creds["host"]}:{db_creds["port"]}/{db_creds["name"]}'
        )
        self._engine = None

    @classmethod
    def is_configured(cls, creds: dict) -> bool:
        return all(creds.get(key) for key in cls.REQUIRED_KEYS)

    @property
    def engine(self):
        if self._engine is None:
            from sqlalchemy import create_engine

            self._engine = create_engine(self.url)
        return self._engine

    def insert(self, records: list) -> int:
        if not records:
            return 0
        from sqlalchemy import text

        columns = list(records[0])
        column_sql = ', '.join(f'"{column}"' for column in columns)
        values_sql = ', '.join(f':p{i}' for i in range(len(columns)))
        params = [{f'p{i}': record.get(column) for i, column in enumerate(columns)} for record in records]
        with self.engine.begin() as conn:
            conn.execute(text(f'insert into "{self.TABLE}" ({column_sql}) values ({values_sql})'), params)
        return len(records)

    def sample_data_exists(self, sample) -> bool:
        from sqlalchemy import text

        with self.engine.connect() as conn:
            row = conn.execute(
                text(f'select 1 from "{self.TABLE}" where "Номер образца" = :sample limit 1'),
                {'sample': str(sample)},
            ).first()
        return row is not None

    def get_similar_variants(self, variant_data: dict) -> list:
        """Earlier reported variants with the same DNA change (variant_data is a context row)."""
        from sqlalchemy import text

        dna_change = str(variant_data.get('variation', '')).split('\n')[0]
        query = text(
            f'select "Номер образца", "Патогенность", "Клиницист", "Дата заключения" '
            f'from "{self.TABLE}" where "Изменение ДНК (HG38) (Изменение белка)" like :pattern'
        )
        with self.engine.connect() as conn:
            rows = conn.execute(query, {'pattern': f'%{dna_change}%'}).mappings().all()
        return [dict(row) for row in rows]


class VariantSource:
    inheritance_map = {
        'Autosomal dominant': 'AD',
        'X-linked dominant': 'XD',
        'Autosomal recessive': 'AR',
        'X-linked recessive': 'XR',
    }

    def __init__(self, sqlite_path: str):
        self.sqlite_path = sqlite_path

    def get_all_samples(self) -> list:
        with sqlite3.connect(self.sqlite_path) as con:
            cur = con.cursor()
            return [row[0] for row in cur.execute('select distinct base__sample_id from sample;').fetchall()]

    def get_variants(self) -> list:
        """Fetch the variants marked in the Note column; bridge legacy schema to the new column names.
        The mark is always returned as variant['base__note'] (text), whichever column holds it."""
        with sqlite3.connect(self.sqlite_path) as con:
            cur = con.cursor()
            variant_cols = [col[1] for col in cur.execute('pragma table_info(variant);').fetchall()]
            note = self._note_expression(variant_cols)
            if note is None:
                return []
            legacy = 'vep_csq__symbol' not in variant_cols
            where = f"{note} in ('1','2','3','4','5','6','7','8')" if legacy else f'{note} is not null'
            rows = cur.execute(f'select *, {note} from variant where {where};').fetchall()
        variants = []
        for *values, mark in rows:
            variant = dict(zip(variant_cols, values))
            variant['base__note'] = mark
            if legacy:
                variant.update(self._annotate_legacy(variant))
            variants.append(variant)
        return variants

    @staticmethod
    def _note_expression(variant_cols: list) -> str | None:
        """SQL for the clinician's mark. wgnote 3.0.0 writes base__note_variant, a column results of OpenCRAVAT
        >= 2.3.1 have instead of base__note; older results only have base__note. Blank counts as no mark."""
        columns = [f"nullif(trim({c}), '')" for c in ('base__note_variant', 'base__note') if c in variant_cols]
        if not columns:
            return None
        return columns[0] if len(columns) == 1 else f'coalesce({", ".join(columns)})'

    def _annotate_legacy(self, variant_data: dict) -> dict:
        extra_vcf_info = self._extra_vcf_info(variant_data)
        for i in range(extra_vcf_info['nblocks']):
            if not extra_vcf_info['CSQ_PICK'][i] == '1':
                continue
            annotation = {
                'vep_csq__symbol': extra_vcf_info['CSQ_SYMBOL'][i],
                'vep_csq__transcript': extra_vcf_info['CSQ_Feature'][i],
                'vep_csq__hgvsc': extra_vcf_info['CSQ_HGVSc'][i].split(':')[-1],
                'vep_csq__hgvsp': extra_vcf_info['CSQ_HGVSp'][i].split(':')[-1],
                'vep_csq__hgvsg': extra_vcf_info['CSQ_HGVSg'][i],
                'vep_csq__consequence': extra_vcf_info['CSQ_Consequence'][i],
                'vep_csq__biotype': extra_vcf_info['CSQ_BIOTYPE'][i],
                'vep_csq__exon': extra_vcf_info['CSQ_EXON'][i],
                'vep_csq__intron': extra_vcf_info['CSQ_INTRON'][i],
                'vep_csq__strand': extra_vcf_info['CSQ_STRAND'][i],
                'vep_csq__codons': extra_vcf_info['CSQ_Codons'][i],
            }
            annotation['vep_csq__refseq'] = (
                extra_vcf_info['CSQ_MANE_SELECT'][i] if extra_vcf_info['CSQ_MANE_SELECT'][i] else None
            )
        annotation['vep_omim_pheno__inher'] = self._inher_from_omim_pheno(variant_data['vep_omim_pheno__pheno'])
        for col in ['filter', 'zygosity', 'ad', 'dp']:
            annotation[f'tagsampler_new__{col}'] = variant_data[f'vevatacmg_postaggregator__{col}']
        annotation['tagsampler_new__samples'] = variant_data['vevatacmg_postaggregator__sample']
        for col in ['id', 'sig']:
            annotation[f'clinvar_new__{col}'] = variant_data[f'clinvar__{col}']
        annotation['clinvar_new__sig_subs'] = annotation['clinvar_new__equivalents'] = annotation[
            'clinvar_new__alternatives'
        ] = None
        return annotation

    def _extra_vcf_info(self, variant_data: dict) -> dict:
        """Make each CSQ block iterable."""
        nblocks = len(variant_data['extra_vcf_info__CSQ_Allele'].split(';'))
        transformed = {'nblocks': nblocks}
        for key, value in variant_data.items():
            if key.startswith('extra_vcf_info__CSQ'):
                value = [''] * nblocks if value is None else value.split(';')
            transformed[key.lstrip('extra_vcf_info__')] = value  # noqa: B005 — inherited bug, docs/issues/clinreport/011
        return transformed

    def _inher_from_omim_pheno(self, phenotype: str) -> str | None:
        if not phenotype:
            return None
        inher = {short for name, short in self.inheritance_map.items() if name in phenotype}
        return ','.join(sorted(inher))
