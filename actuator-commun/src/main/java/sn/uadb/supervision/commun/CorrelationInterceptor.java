package sn.uadb.supervision.commun;

import java.io.IOException;
import org.springframework.http.HttpRequest;
import org.springframework.http.client.ClientHttpRequestExecution;
import org.springframework.http.client.ClientHttpRequestInterceptor;
import org.springframework.http.client.ClientHttpResponse;

/** À ajouter aux RestClient : transmet l'identifiant de corrélation au service appelé. */
public class CorrelationInterceptor implements ClientHttpRequestInterceptor {

    @Override
    public ClientHttpResponse intercept(HttpRequest requete, byte[] corps, ClientHttpRequestExecution suite)
            throws IOException {
        String id = Correlation.courant();
        if (id != null) {
            requete.getHeaders().set(Correlation.ENTETE, id);
        }
        return suite.execute(requete, corps);
    }
}
