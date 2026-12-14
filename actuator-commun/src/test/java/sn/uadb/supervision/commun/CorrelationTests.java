package sn.uadb.supervision.commun;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;
import org.springframework.http.HttpMethod;
import org.springframework.http.client.ClientHttpRequestExecution;
import org.springframework.mock.http.client.MockClientHttpRequest;
import org.springframework.mock.http.client.MockClientHttpResponse;

class CorrelationTests {

    @Test
    void unIdentifiantSurEstGarde() {
        assertThat(Correlation.accepterOuCreer("commande-2026-0001")).isEqualTo("commande-2026-0001");
    }

    @Test
    void absentTropCourtTropLongOuDangereuxEstRemplace() {
        for (String recu : new String[] {null, "", "abc", "x".repeat(65), "abcdefgh\nERROR faux", "abcdefgh<script>"}) {
            assertThat(Correlation.accepterOuCreer(recu)).as(String.valueOf(recu)).matches("[0-9a-f-]{36}");
        }
    }

    @Test
    void lIntercepteurTransmetLIdentifiantDuFilCourant() throws IOException {
        var requete = new MockClientHttpRequest(HttpMethod.GET, "http://catalogue-service/api/produits");
        ClientHttpRequestExecution suite = (r, corps) -> new MockClientHttpResponse(new byte[0], 200);
        MDC.put(Correlation.CLE, "essai-intercepteur-01");
        try {
            new CorrelationInterceptor().intercept(requete, new byte[0], suite);
        } finally {
            MDC.remove(Correlation.CLE);
        }
        assertThat(requete.getHeaders().getFirst(Correlation.ENTETE)).isEqualTo("essai-intercepteur-01");
    }

    @Test
    void sansRequeteEnCoursLIntercepteurNAjouteRien() throws IOException {
        var requete = new MockClientHttpRequest(HttpMethod.GET, "http://catalogue-service/api/produits");
        new CorrelationInterceptor().intercept(requete, new byte[0], (r, corps) -> new MockClientHttpResponse(new byte[0], 200));
        assertThat(requete.getHeaders().containsHeader(Correlation.ENTETE)).isFalse();
    }
}
