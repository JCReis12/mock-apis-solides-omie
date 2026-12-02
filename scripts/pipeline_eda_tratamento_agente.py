from pathlib import Path
import re
import unicodedata
import pandas as pd

# ==============================================================================
# DIRETÓRIOS DA PIPELINE
# ==============================================================================
BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "data" / "raw"
PROCESSED_DIR = BASE_DIR / "data" / "processed"
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)


# ========================== NORMALIZAÇÃO ===============================
def extrair_digitos_cpf(valor: object) -> str:
    """Remove pontos, traços e espaços do CPF, retornando apenas os dígitos."""
    if pd.isna(valor):
        return ""
    return re.sub(r"\D", "", str(valor))


def formatar_cpf(digitos: str) -> str:
    """Aplica máscara padrão XXX.XXX.XXX-XX em CPFs válidos de 11 dígitos."""
    if len(digitos) != 11:
        return ""
    return f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}"


def normalizar_chave_busca(texto: object) -> str:
    """Remove acentos e converte para minúsculas para facilitar buscas do Agente."""
    if pd.isna(texto):
        return ""
    sem_acento = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


def padronizar_texto(texto: object, valor_padrao: str = "Não informado") -> str:
    """Remove espaços extras e uniformiza capitalização preservando siglas de negócio."""
    if pd.isna(texto) or str(texto).strip() == "":
        return valor_padrao
    limpo = re.sub(r"\s+", " ", str(texto)).strip()
    preposicoes = {"de", "da", "do", "das", "dos", "e", "em", "para", "com"}
    siglas = {"TI", "RH", "CLT", "PJ", "GCP", "IDE", "ASO", "CONARH", "N2", "CTO", "BI", "VR/VA"}
    palavras = []
    for idx, token in enumerate(limpo.split(" ")):
        if token.upper() in siglas:
            palavras.append(token.upper())
        elif idx > 0 and token.lower() in preposicoes:
            palavras.append(token.lower())
        else:
            palavras.append(token.capitalize())
    return " ".join(palavras)


def registrar_quarentena(
    quarentena: list[dict],
    origem: str,
    chave_registro: object,
    motivo: str,
    detalhe: str,
) -> None:
    """Armazena registros inválidos/anômalos em log de auditoria para revisão humana."""
    quarentena.append(
        {
            "tabela_origem": origem,
            "chave_registro": str(chave_registro),
            "motivo_quarentena": motivo,
            "detalhe": detalhe,
        }
    )


# ==============================================================================
# FASE 2 — EDA (ANÁLISE EXPLORATÓRIA VOLTADA À QUALIDADE DOS DADOS DO AGENTE)
# ==============================================================================
# Diferente de uma EDA estatística para modelos preditivos, aqui o foco é
# mapear problemas operacionais que fariam o Agente errar respostas ou falhar
# ao cruzar informações entre ferramentas (BigQuery, Sólides, Omie, People,
# Onfly/Flash e Observabilidade):
#   1. Inventário de volume, colunas, valores nulos e duplicatas por chave;
#   2. Consistência de chaves de cruzamento (CPF válido e padronizado);
#   3. Integridade referencial (ex.: despesas no Omie sem colaborador no BigQuery);
#   4. Sujeira textual (espaços sobrando, caixa inconsistente em categorias/áreas);
#   5. Violações de regras de negócio (salários/valores negativos ou absurdos,
#      datas inválidas, métricas de observabilidade fora do intervalo esperado).
# ==============================================================================
def executar_eda_qualidade(bases_raw: dict[str, pd.DataFrame]) -> None:
    print("=" * 78)
    print("FASE 2 — EDA (DIAGNÓSTICO DE QUALIDADE DOS DADOS DAS FERRAMENTAS)")
    print("=" * 78)

    # 1. Inventário estrutural: linhas, colunas, nulos e duplicatas por chave
    chaves_primarias = {
        "bigquery": "colaborador_id",
        "solides": "colaborador_id",
        "omie": "id_lancamento",
        "people": "colaborador_id",
        "onfly_flash": "id_registro",
        "observabilidade": "system_id",
    }
    print("\n[EDA 1] Inventário de Tabelas, Nulos e Duplicatas por Chave Primária")
    for nome, df in bases_raw.items():
        chave = chaves_primarias[nome]
        dups_chave = int(df.duplicated(subset=[chave]).sum()) if chave in df.columns else 0
        nulos_por_col = {col: int(qtd) for col, qtd in df.isna().sum().items() if qtd > 0}
        print(
            f"  • {nome:16s} | {df.shape[0]:2d} linhas x {df.shape[1]:2d} cols | "
            f"duplicatas({chave})={dups_chave} | nulos={nulos_por_col}"
        )

    # 2. Auditoria das chaves de cruzamento (CPF) entre ferramentas
    print("\n[EDA 2] Auditoria da Chave de Integração (CPF) entre Sistemas")
    cpfs_validos_bq = set()
    for nome in ["bigquery", "solides", "omie", "onfly_flash"]:
        df = bases_raw[nome]
        digitos = df["colaborador_cpf"].apply(extrair_digitos_cpf)
        invalidos = int((digitos.str.len() != 11).sum())
        sem_mascara = int(
            ((digitos.str.len() == 11) & ~df["colaborador_cpf"].astype(str).str.contains(r"\.", na=False)).sum()
        )
        if nome == "bigquery":
            cpfs_validos_bq = set(digitos[digitos.str.len() == 11])
        orfaos = int((~digitos.isin(cpfs_validos_bq) & (digitos.str.len() == 11)).sum()) if nome != "bigquery" else 0
        print(
            f"  • {nome:16s} | CPFs inválidos={invalidos} | sem máscara={sem_mascara} | "
            f"órfãos (não existem no BigQuery)={orfaos}"
        )

    # 3. Auditoria de sujeira textual (espaços/caixa inconsistentes)
    print("\n[EDA 3] Inconsistências Textuais (Departamentos, Categorias e Status)")
    print("  • Departamentos brutos (BigQuery):", bases_raw["bigquery"]["departamento"].dropna().unique().tolist())
    print("  • Categorias brutas (Omie):       ", bases_raw["omie"]["categoria"].dropna().unique().tolist())
    print("  • Plataformas brutas (Onfly/Flash):", bases_raw["onfly_flash"]["plataforma"].dropna().unique().tolist())

    # 4. Auditoria de violações de regras de negócio (valores impossíveis / datas quebradas)
    print("\n[EDA 4] Violações de Regras de Negócio Detectadas")
    datas_invalidas = int(pd.to_datetime(bases_raw["bigquery"]["data_admissao"], errors="coerce").isna().sum())
    salarios = pd.to_numeric(bases_raw["solides"]["salario_base"], errors="coerce")
    salarios_invalidos = int(((salarios <= 0) | (salarios > 100000) | salarios.isna()).sum())

    valores_omie = pd.to_numeric(bases_raw["omie"]["valor"], errors="coerce")
    despesas_invalidas = int(((valores_omie <= 0) | (valores_omie > 50000) | valores_omie.isna()).sum())

    checkins = pd.to_numeric(bases_raw["people"]["wellhub_checkins_mes"], errors="coerce")
    dep_saude = pd.to_numeric(bases_raw["people"]["sulamerica_dependentes"], errors="coerce")
    saldo_flash = pd.to_numeric(bases_raw["people"]["flash_saldo_atual"], errors="coerce")
    anomalias_people = int(((checkins > 31) | (dep_saude < 0) | (saldo_flash < 0)).sum())

    disp = pd.to_numeric(bases_raw["observabilidade"]["availability_percent"], errors="coerce")
    lat = pd.to_numeric(bases_raw["observabilidade"]["latency_p95_ms"], errors="coerce")
    anomalias_obs = int(((disp < 0) | (disp > 100) | (lat < 0)).sum())

    print(f"  • Datas de admissão inválidas (BigQuery)             : {datas_invalidas}")
    print(f"  • Salários nulos, negativos ou > R$ 100k (Sólides)   : {salarios_invalidos}")
    print(f"  • Despesas nulas, negativas ou > R$ 50k (Omie)       : {despesas_invalidas}")
    print(f"  • Inconsistências de benefícios (People)             : {anomalias_people}")
    print(f"  • Métricas impossíveis de telemetria (Observab.)     : {anomalias_obs}")


# ==============================================================================
# FASE 3 — DATA PREPARATION (LIMPEZA, NORMALIZAÇÃO E ENRIQUECIMENTO PRO AGENTE)
# ==============================================================================
# Regras adotadas para garantir confiabilidade máxima no Agente Corporativo:
#   1. Padronizar textos, siglas, datas (YYYY-MM-DD), competências (YYYY-MM) e CPFs;
#   2. Remover duplicatas mantendo o registro mais consistente por chave primária;
#   3. Remover colunas técnicas sem utilidade semântica (hashes, logs de schema);
#   4. NÃO inventar valores financeiros (salários ou despesas corrompidos/nulos
#      são encaminhados para quarentena com motivo explícito para auditoria);
#   5. Recalcular totais derivados (ex.: custo_fixo_total) e gerar colunas de
#      enriquecimento prontas para o Agente (chaves de busca, canais padronizados,
#      severidade de alerta e visão consolidada multi-fonte).
# ==============================================================================

def tratar_bigquery(df_raw: pd.DataFrame, quarentena: list[dict]) -> pd.DataFrame:
    """[Data Preparation] Normaliza a tabela mestra de colaboradores (BigQuery)."""
    df = df_raw.copy()

    # Descarte de colunas técnicas sem valor para o Agente
    df = df.drop(columns=[c for c in ["hash_sincronizacao_interna", "ruido_log_sistema"] if c in df.columns])

    # Padronização textual e de chaves
    df["nome"] = df["nome"].apply(padronizar_texto)
    df["cargo"] = df["cargo"].apply(padronizar_texto)
    df["departamento"] = df["departamento"].apply(padronizar_texto)
    df["centro_custo"] = df["centro_custo"].astype(str).str.strip().str.upper()
    df["regime_contratacao"] = df["regime_contratacao"].astype(str).str.strip().str.upper()
    df["status"] = df["status"].apply(padronizar_texto)
    df["gestor_direto"] = df["gestor_direto"].apply(lambda v: padronizar_texto(v, "Não informado"))

    df["email_corporativo"] = df["email_corporativo"].fillna("").astype(str).str.strip().str.lower()
    df.loc[df["email_corporativo"] == "", "email_corporativo"] = "nao.informado@inovanet.tech"

    df["cpf_limpo"] = df["colaborador_cpf"].apply(extrair_digitos_cpf)
    df["colaborador_cpf"] = df["cpf_limpo"].apply(formatar_cpf)
    df["data_admissao_dt"] = pd.to_datetime(df["data_admissao"], errors="coerce")

    # Segregação de registros com CPF ou data de admissão inválidos para quarentena
    mask_invalido = (df["cpf_limpo"].str.len() != 11) | df["data_admissao_dt"].isna()
    for _, row in df[mask_invalido].iterrows():
        registrar_quarentena(
            quarentena,
            "bigquery_dados_estaticos",
            row["colaborador_id"],
            "chave_ou_data_invalida",
            f"CPF='{row['cpf_limpo']}' | data_admissao='{row['data_admissao']}'",
        )

    df = df[~mask_invalido].copy()
    df["data_admissao"] = df["data_admissao_dt"].dt.strftime("%Y-%m-%d")
    df = df.drop(columns=["data_admissao_dt"])

    # Deduplicação por colaborador_id
    df = df.drop_duplicates(subset=["colaborador_id"], keep="first")

    # Enriquecimento: coluna sem acento para facilitar buscas por nome pelo Agente
    df["chave_busca_nome"] = df["nome"].apply(normalizar_chave_busca)

    return df.sort_values("colaborador_id").reset_index(drop=True)


def tratar_solides(df_raw: pd.DataFrame, ids_validos: set[int], quarentena: list[dict]) -> pd.DataFrame:
    """[Data Preparation] Limpa folha e benefícios fixos (Sólides RH)."""
    df = df_raw.copy()

    # Remoção de coluna técnica
    df = df.drop(columns=[c for c in ["versao_schema_interno"] if c in df.columns])

    # Padronização de textos e CPF
    df["nome"] = df["nome"].apply(padronizar_texto)
    df["cargo"] = df["cargo"].apply(padronizar_texto)
    df["departamento"] = df["departamento"].apply(padronizar_texto)
    df["status"] = df["status"].apply(padronizar_texto)
    df["cpf_limpo"] = df["colaborador_cpf"].apply(extrair_digitos_cpf)
    df["colaborador_cpf"] = df["cpf_limpo"].apply(formatar_cpf)

    # Deduplicação e validação de integridade com a tabela mestra do BigQuery
    df = df.drop_duplicates(subset=["colaborador_id"], keep="first")
    df = df[df["colaborador_id"].isin(ids_validos)].copy()

    # Conversão numérica segura
    cols_beneficios = [
        "vale_refeicao_alimentacao",
        "plano_saude_sulamerica",
        "wellhub_gympass",
        "auxilio_home_office",
    ]
    df["salario_base"] = pd.to_numeric(df["salario_base"], errors="coerce")
    for col in cols_beneficios:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0).clip(lower=0.0).round(2)

    # Auditoria de regra de negócio: salários ausentes, negativos ou absurdos vão para quarentena
    # e ficam como pendentes (NaN + status_validacao_folha) — nunca inventamos salário!
    mask_sal_invalido = df["salario_base"].isna() | (df["salario_base"] <= 0.0) | (df["salario_base"] > 100000.0)
    for _, row in df[mask_sal_invalido].iterrows():
        registrar_quarentena(
            quarentena,
            "solides_colaboradores",
            row["colaborador_id"],
            "salario_invalido_ou_ausente",
            f"colaborador='{row['nome']}' | salario_base_bruto={row['salario_base']}",
        )

    df["status_validacao_folha"] = "Validado"
    df.loc[mask_sal_invalido, "status_validacao_folha"] = "Pendente Revisão RH"
    df.loc[mask_sal_invalido, "salario_base"] = pd.NA

    # Recálculo confiável dos totais fixos
    df["total_beneficios_fixos"] = df[cols_beneficios].sum(axis=1).round(2)
    df["custo_fixo_total"] = (df["salario_base"] + df["total_beneficios_fixos"]).round(2)

    return df.sort_values("colaborador_id").reset_index(drop=True)


def tratar_omie(df_raw: pd.DataFrame, cpfs_validos: set[str], quarentena: list[dict]) -> pd.DataFrame:
    """[Data Preparation] Normaliza lançamentos financeiros e remove inválidos (Omie)."""
    df = df_raw.copy()

    # Descarte de colunas de ruído
    df = df.drop(columns=[c for c in ["ruido_estocastico"] if c in df.columns])

    # Padronização de chaves, textos e datas
    df["cpf_limpo"] = df["colaborador_cpf"].apply(extrair_digitos_cpf)
    df["colaborador_cpf"] = df["cpf_limpo"].apply(formatar_cpf)
    df["periodo"] = df["periodo"].astype(str).str.strip()
    df["categoria"] = df["categoria"].apply(padronizar_texto)
    df["origem_integracao"] = df["origem_integracao"].astype(str).str.strip()
    df["descricao"] = df["descricao"].astype(str).str.strip()
    df["status_pagamento"] = df["status_pagamento"].apply(padronizar_texto)
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")

    # Deduplicação por id_lancamento
    df = df.drop_duplicates(subset=["id_lancamento"], keep="first")

    # Validação de regras de negócio e integridade referencial
    mask_invalido = (
        ~df["cpf_limpo"].isin(cpfs_validos)
        | ~df["periodo"].str.match(r"^\d{4}-\d{2}$", na=False)
        | df["valor"].isna()
        | (df["valor"] <= 0.0)
        | (df["valor"] > 50000.0)
    )
    for _, row in df[mask_invalido].iterrows():
        registrar_quarentena(
            quarentena,
            "omie_despesas",
            row["id_lancamento"],
            "lancamento_invalido_ou_orfao",
            f"CPF='{row['cpf_limpo']}' | periodo='{row['periodo']}' | valor={row['valor']}",
        )

    df = df[~mask_invalido].copy()
    df["valor"] = df["valor"].round(2)

    # Enriquecimento: canal padronizado para facilitar filtros do Agente
    def normalizar_canal(origem: str) -> str:
        texto = origem.lower()
        if "onfly" in texto:
            return "Onfly"
        if "flash" in texto:
            return "Flash"
        return "Direto Omie"

    df["canal_padronizado"] = df["origem_integracao"].apply(normalizar_canal)

    return df.sort_values(["periodo", "data_lancamento", "id_lancamento"]).reset_index(drop=True)


def tratar_people(df_raw: pd.DataFrame, ids_validos: set[int], quarentena: list[dict]) -> pd.DataFrame:
    """[Data Preparation] Normaliza benefícios e capacitações (Ecossistema People)."""
    df = df_raw.copy()

    # Padronização de textos
    df["nome"] = df["nome"].apply(padronizar_texto)
    for col in [
        "sulamerica_status",
        "wellhub_status",
        "porto_seguro_status",
        "flash_status",
        "vixting_aso_status",
        "alura_licenca",
    ]:
        df[col] = df[col].apply(padronizar_texto)

    df["vixting_proximo_aso"] = df["vixting_proximo_aso"].fillna("Não aplicável").astype(str).str.strip()
    df.loc[df["vixting_proximo_aso"] == "", "vixting_proximo_aso"] = "Não aplicável"

    df = df.drop_duplicates(subset=["colaborador_id"], keep="first")
    df = df[df["colaborador_id"].isin(ids_validos)].copy()

    # Saneamento de campos numéricos fora de regra de negócio (com log em quarentena)
    for col in [
        "sulamerica_dependentes",
        "sulamerica_custo_mensal",
        "wellhub_checkins_mes",
        "wellhub_custo_mensal",
        "flash_saldo_atual",
    ]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    regras_people = [
        ("sulamerica_dependentes", df["sulamerica_dependentes"] < 0, "dependentes negativos"),
        ("wellhub_checkins_mes", (df["wellhub_checkins_mes"] < 0) | (df["wellhub_checkins_mes"] > 31), "check-ins > 31 dias"),
        ("flash_saldo_atual", df["flash_saldo_atual"] < 0, "saldo Flash negativo"),
    ]
    for col, mask, desc in regras_people:
        for _, row in df[mask.fillna(False)].iterrows():
            registrar_quarentena(
                quarentena,
                "people_beneficios_capacitacao",
                row["colaborador_id"],
                f"anomalia_{col}",
                f"{desc}: valor_bruto={row[col]} (zerado/anulado para segurança)",
            )
        df.loc[mask.fillna(False), col] = pd.NA

    df["sulamerica_dependentes"] = df["sulamerica_dependentes"].fillna(0).astype(int)
    df["wellhub_checkins_mes"] = df["wellhub_checkins_mes"].fillna(0).astype(int)
    df["flash_saldo_atual"] = df["flash_saldo_atual"].fillna(0.0).round(2)

    # Enriquecimento: classificação legível de uso do Wellhub para o Agente
    def classificar_uso_wellhub(row: pd.Series) -> str:
        if row["wellhub_status"] != "Ativo":
            return "Não aderente"
        checkins = row["wellhub_checkins_mes"]
        if checkins == 0:
            return "Ativo sem uso"
        if checkins <= 8:
            return "Uso baixo"
        if checkins <= 15:
            return "Uso regular"
        return "Uso frequente"

    df["classificacao_uso_wellhub"] = df.apply(classificar_uso_wellhub, axis=1)

    return df.sort_values("colaborador_id").reset_index(drop=True)


def tratar_onfly_flash(df_raw: pd.DataFrame, cpfs_validos: set[str], quarentena: list[dict]) -> pd.DataFrame:
    """[Data Preparation] Normaliza lançamentos granulares de viagens (Onfly) e reembolsos (Flash)."""
    df = df_raw.copy()

    df["plataforma"] = df["plataforma"].apply(padronizar_texto)
    df["cpf_limpo"] = df["colaborador_cpf"].apply(extrair_digitos_cpf)
    df["colaborador_cpf"] = df["cpf_limpo"].apply(formatar_cpf)
    df["categoria"] = df["categoria"].apply(padronizar_texto)
    df["status_aprovacao"] = df["status_aprovacao"].apply(padronizar_texto)
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")

    df = df.drop_duplicates(subset=["id_registro"], keep="first")

    mask_invalido = (
        ~df["cpf_limpo"].isin(cpfs_validos)
        | df["valor"].isna()
        | (df["valor"] <= 0.0)
        | (df["valor"] > 50000.0)
    )
    for _, row in df[mask_invalido].iterrows():
        registrar_quarentena(
            quarentena,
            "onfly_flash_despesas",
            row["id_registro"],
            "valor_ou_cpf_invalido",
            f"plataforma='{row['plataforma']}' | CPF='{row['cpf_limpo']}' | valor={row['valor']}",
        )

    df = df[~mask_invalido].copy()
    df["valor"] = df["valor"].round(2)

    return df.sort_values(["periodo", "data_despesa", "id_registro"]).reset_index(drop=True)


def tratar_observabilidade(df_raw: pd.DataFrame, quarentena: list[dict]) -> pd.DataFrame:
    """[Data Preparation] Limpa telemetria e classifica severidade de alertas dos conectores."""
    df = df_raw.copy()

    df["system_id"] = df["system_id"].astype(str).str.strip().str.lower()
    df["health"] = df["health"].astype(str).str.strip().str.lower()
    df["integration_state"] = df["integration_state"].astype(str).str.strip().str.lower()
    df = df.drop_duplicates(subset=["system_id"], keep="first")

    for col in ["availability_percent", "latency_p95_ms", "error_rate_percent"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    mask_invalido = (
        df["system_id"].str.contains("outlier_test", na=False)
        | (df["availability_percent"] < 0)
        | (df["availability_percent"] > 100)
        | (df["latency_p95_ms"] < 0)
    )
    for _, row in df[mask_invalido.fillna(False)].iterrows():
        registrar_quarentena(
            quarentena,
            "observabilidade_conectores",
            row["system_id"],
            "metrica_telemetria_invalida",
            f"availability={row['availability_percent']} | latency_p95={row['latency_p95_ms']}",
        )

    df = df[~mask_invalido.fillna(False)].copy()
    df["reason"] = df["reason"].fillna("nenhum")

    def classificar_severidade(row: pd.Series) -> str:
        if row["health"] == "unavailable" or row["reason"] == "auth_error":
            return "CRÍTICO"
        if row["health"] in {"degraded", "maintenance"}:
            return "ATENÇÃO"
        if row["health"] == "available":
            return "SAUDÁVEL"
        return "NÃO CONFIGURADO"

    df["severidade_alerta"] = df.apply(classificar_severidade, axis=1)

    return df.reset_index(drop=True)


def gerar_visao_consolidada_agente(
    df_bq: pd.DataFrame,
    df_solides: pd.DataFrame,
    df_omie: pd.DataFrame,
    df_people: pd.DataFrame,
    periodo_alvo: str = "2026-10",
) -> pd.DataFrame:
    """
    [Data Preparation — Enriquecimento Final (Camada Gold)]
    Cruza BigQuery + Sólides + Omie (competência alvo) + People em uma visão única
    normalizada pronta para consultas diretas do Agente no Gemini Enterprise.
    """
    omie_mes = df_omie[df_omie["periodo"] == periodo_alvo].copy()

    agg_omie = (
        omie_mes.groupby("cpf_limpo")
        .agg(
            qtd_lancamentos_omie=("id_lancamento", "count"),
            total_despesas_variaveis=("valor", "sum"),
        )
        .reset_index()
    )

    totais_canal = (
        omie_mes.pivot_table(
            index="cpf_limpo",
            columns="canal_padronizado",
            values="valor",
            aggfunc="sum",
            fill_value=0.0,
        )
        .reset_index()
    )
    for canal, destino in [("Onfly", "total_onfly"), ("Flash", "total_flash"), ("Direto Omie", "total_direto_omie")]:
        totais_canal[destino] = totais_canal[canal] if canal in totais_canal.columns else 0.0
    totais_canal = totais_canal[["cpf_limpo", "total_onfly", "total_flash", "total_direto_omie"]]

    consolidado = (
        df_bq[
            [
                "colaborador_id",
                "nome",
                "chave_busca_nome",
                "colaborador_cpf",
                "cpf_limpo",
                "cargo",
                "departamento",
                "centro_custo",
                "regime_contratacao",
                "status",
                "data_admissao",
                "gestor_direto",
            ]
        ]
        .merge(
            df_solides[
                [
                    "colaborador_id",
                    "salario_base",
                    "total_beneficios_fixos",
                    "custo_fixo_total",
                    "status_validacao_folha",
                ]
            ],
            on="colaborador_id",
            how="left",
        )
        .merge(
            df_people[
                [
                    "colaborador_id",
                    "sulamerica_plano",
                    "sulamerica_dependentes",
                    "wellhub_plano",
                    "classificacao_uso_wellhub",
                    "vixting_aso_status",
                    "alura_licenca",
                ]
            ],
            on="colaborador_id",
            how="left",
        )
        .merge(agg_omie, on="cpf_limpo", how="left")
        .merge(totais_canal, on="cpf_limpo", how="left")
    )

    consolidado["periodo_referencia"] = periodo_alvo
    consolidado["qtd_lancamentos_omie"] = consolidado["qtd_lancamentos_omie"].fillna(0).astype(int)
    for col in ["total_despesas_variaveis", "total_onfly", "total_flash", "total_direto_omie"]:
        consolidado[col] = consolidado[col].fillna(0.0).round(2)

    # Só calcula custo total consolidado quando a folha do colaborador está validada
    consolidado["custo_total_mensal"] = (
        consolidado["custo_fixo_total"] + consolidado["total_despesas_variaveis"]
    ).round(2)

    def gerar_resumo_agente(row: pd.Series) -> str:
        if row["status_validacao_folha"] != "Validado":
            return (
                f"{row['nome']} (ID {row['colaborador_id']}, {row['departamento']}): "
                f"Folha em revisão pelo RH (salário não confirmado); "
                f"Despesas variáveis ({row['periodo_referencia']}): R$ {row['total_despesas_variaveis']:,.2f}."
            )
        return (
            f"{row['nome']} (ID {row['colaborador_id']}, {row['cargo']} - {row['departamento']}, CC {row['centro_custo']}): "
            f"Fixo R$ {row['custo_fixo_total']:,.2f} + Variável ({row['periodo_referencia']}) "
            f"R$ {row['total_despesas_variaveis']:,.2f} = Total R$ {row['custo_total_mensal']:,.2f}."
        )

    consolidado["resumo_agente"] = consolidado.apply(gerar_resumo_agente, axis=1)

    return consolidado.sort_values("colaborador_id").reset_index(drop=True)


# ==============================================================================
# EXECUÇÃO PRINCIPAL
# ==============================================================================
def main() -> None:
    bases_raw = {
        "bigquery": pd.read_csv(RAW_DIR / "bigquery_dados_estaticos_raw.csv"),
        "solides": pd.read_csv(RAW_DIR / "solides_colaboradores_raw.csv"),
        "omie": pd.read_csv(RAW_DIR / "omie_despesas_raw.csv"),
        "people": pd.read_csv(RAW_DIR / "people_beneficios_capacitacao_raw.csv"),
        "onfly_flash": pd.read_csv(RAW_DIR / "onfly_flash_despesas_raw.csv"),
        "observabilidade": pd.read_csv(RAW_DIR / "observabilidade_conectores_raw.csv"),
    }

    # FASE 2 — EDA (Auditoria de qualidade antes da limpeza)
    executar_eda_qualidade(bases_raw)

    # FASE 3 — Data Preparation (Limpeza, Normalização, Quarentena e Enriquecimento)
    print("\n" + "=" * 78)
    print("FASE 3 — DATA PREPARATION (LIMPEZA, NORMALIZAÇÃO E QUARENTENA)")
    print("=" * 78)

    quarentena: list[dict] = []

    df_bq = tratar_bigquery(bases_raw["bigquery"], quarentena)
    ids_validos = set(df_bq["colaborador_id"].tolist())
    cpfs_validos = set(df_bq["cpf_limpo"].tolist())

    df_solides = tratar_solides(bases_raw["solides"], ids_validos, quarentena)
    df_omie = tratar_omie(bases_raw["omie"], cpfs_validos, quarentena)
    df_people = tratar_people(bases_raw["people"], ids_validos, quarentena)
    df_onfly_flash = tratar_onfly_flash(bases_raw["onfly_flash"], cpfs_validos, quarentena)
    df_obs = tratar_observabilidade(bases_raw["observabilidade"], quarentena)
    df_consolidado = gerar_visao_consolidada_agente(df_bq, df_solides, df_omie, df_people, periodo_alvo="2026-10")
    df_quarentena = pd.DataFrame(quarentena)

    saidas = {
        "bigquery_dados_estaticos_tratado.csv": df_bq,
        "solides_colaboradores_tratado.csv": df_solides,
        "omie_despesas_tratado.csv": df_omie,
        "people_beneficios_capacitacao_tratado.csv": df_people,
        "onfly_flash_despesas_tratado.csv": df_onfly_flash,
        "observabilidade_conectores_tratado.csv": df_obs,
        "visao_consolidada_custos_agente.csv": df_consolidado,
        "registros_quarentena.csv": df_quarentena,
    }

    print("\n[EXPORTAÇÃO] Datasets normalizados salvos em data/processed/:")
    for arquivo, df_out in saidas.items():
        df_out.to_csv(PROCESSED_DIR / arquivo, index=False, encoding="utf-8")
        print(f"  ✓ {arquivo:45s} ({df_out.shape[0]:2d} linhas x {df_out.shape[1]:2d} colunas)")

    print(f"\n[QUARENTENA] Total de anomalias isoladas para revisão humana: {len(df_quarentena)}")
    for item in quarentena:
        print(f"  ! [{item['tabela_origem']}] chave={item['chave_registro']} -> {item['motivo_quarentena']} ({item['detalhe']})")

    print("\n[AMOSTRA PARA O AGENTE — VISÃO CONSOLIDADA 2026-10]")
    for linha in df_consolidado["resumo_agente"]:
        print(f"  • {linha}")


if __name__ == "__main__":
    main()
